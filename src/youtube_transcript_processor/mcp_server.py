#!/usr/bin/env python3
"""
MCP server exposing the youtube_transcripts data (search, listing, and
scan/ingest of trusted channels) as tools for agents.

Two-tier design for anything that touches the YouTube API or writes data:
  - "check" tools are read-only and cheap (metadata only).
  - "ingest" tools actually fetch transcripts, chunk, embed, and write to
    ChromaDB -- deliberately separate so an agent (or the user) reviews what's
    new before committing to the heavier, quota-consuming fetch.

Scope: channel tools only operate on channels already listed in sources.config
(the "trusted channels" list). Ad-hoc/arbitrary channel discovery is not
implemented yet -- unknown channels return an error naming the configured ones.
"""
import json
import os
from typing import Optional

import dotenv
dotenv.load_dotenv()

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from .config import load_config
from .query_service import QueryService, find_channel_entry, list_configured_channels
from .video_utils import check_video_status, extract_video_id

mcp = FastMCP("youtube_transcripts_mcp")

_processor = None


def _get_processor():
    """Lazily construct the full YouTubeChannelProcessor (needs YT_API_KEY, loads embedding model)."""
    global _processor
    if _processor is None:
        from .processor import YouTubeChannelProcessor
        _processor = YouTubeChannelProcessor()
    return _processor


# ---------------------------------------------------------------------------
# Read-only search / listing tools
# ---------------------------------------------------------------------------

class SearchInput(BaseModel):
    query: str = Field(..., description="Natural-language search query", min_length=2, max_length=500)
    channel: Optional[str] = Field(
        default=None,
        description="Restrict to one configured channel by its 'name' or display name (e.g. 'DaveShap' or 'David Shapiro'). Omit to search across all configured channels.",
    )
    n_results: int = Field(default=5, description="Max results to return", ge=1, le=20)


@mcp.tool(
    name="search_transcripts",
    annotations={"title": "Search Video Transcripts", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def search_transcripts(params: SearchInput) -> str:
    """Semantic search over raw transcript chunks from ingested videos.

    Use this to find what was actually said in videos matching a topic. Each
    result is a ~1200-char transcript chunk with metadata (video title, url,
    published_at, channel) and a distance score (lower = more relevant).

    Returns JSON: {"results": [{"text": str, "metadata": {...}, "distance": float}]}
    or {"error": str} if an unknown channel was given.
    """
    result = QueryService.instance().search(params.query, "raw", params.channel, params.n_results)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool(
    name="search_canon_facts",
    annotations={"title": "Search Extracted Canon Facts", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def search_canon_facts(params: SearchInput) -> str:
    """Semantic search over heuristically-extracted "canon facts" (rules, claims,
    named entities) rather than raw transcript text -- narrower and more
    fact-dense than search_transcripts, useful for lore/world-building lookups.

    Returns JSON: {"results": [{"text": str, "metadata": {...}, "distance": float}]}
    or {"error": str} if an unknown channel was given.
    """
    result = QueryService.instance().search(params.query, "canon", params.channel, params.n_results)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool(
    name="list_channels",
    annotations={"title": "List Configured Channels", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def list_channels() -> str:
    """List every channel currently configured in sources.config (the trusted-channel list).

    Use this first to discover valid values for the 'channel' parameter on the
    other tools -- unknown channel names are rejected.

    Returns JSON: {"channels": [{"name", "channel_name", "channel_id", "raw_collection", "canon_collection"}]}
    """
    return json.dumps({"channels": list_configured_channels()}, indent=2, ensure_ascii=False)


class VideoIdInput(BaseModel):
    video_id: str = Field(..., description="YouTube video ID (11 chars), e.g. 'dQw4w9WgXcQ'", min_length=1, max_length=32)


@mcp.tool(
    name="get_video_transcript",
    annotations={"title": "Get Full Video Transcript", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def get_video_transcript(params: VideoIdInput) -> str:
    """Fetch the full stored transcript and metadata for one already-ingested video by ID.

    Unlike search_transcripts (which returns relevant chunks), this returns the
    entire transcript text in one call. Only works for videos already ingested
    via ingest_channel_videos.

    Returns JSON: {"video": {video_id, title, url, status, text, ...}} or {"error": str}.
    """
    result = QueryService.instance().get_video_transcript(params.video_id)
    return json.dumps(result, indent=2, ensure_ascii=False)


class ChannelInput(BaseModel):
    channel: str = Field(..., description="Channel 'name' or display name as it appears in list_channels", min_length=1)
    limit: int = Field(default=10, description="Max videos to return", ge=1, le=100)


@mcp.tool(
    name="list_recent_videos",
    annotations={"title": "List Recently Ingested Videos", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def list_recent_videos(params: ChannelInput) -> str:
    """List the most recently published videos already ingested for one configured channel.

    This reads what's already been fetched/stored -- it does not hit the
    YouTube API. Use check_channel_for_new_videos to see what's new on YouTube
    but not yet ingested.

    Returns JSON: {"videos": [{video_id, title, published_at, url, status}]} or {"error": str}.
    """
    result = QueryService.instance().list_recent_videos(params.channel, params.limit)
    return json.dumps(result, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Video availability check
# ---------------------------------------------------------------------------

class VideoAvailabilityInput(BaseModel):
    video_url_or_id: str = Field(
        ...,
        description="A YouTube video URL (watch/youtu.be/shorts/embed/live) or a bare 11-char video ID",
        min_length=1,
        max_length=500,
    )


@mcp.tool(
    name="check_video_available",
    annotations={"title": "Check If a Video Is Live/Public", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
)
def check_video_available(params: VideoAvailabilityInput) -> str:
    """Check whether a YouTube video actually exists and is publicly viewable, before
    attempting to transcribe/embed it. Catches the "silent failure" case -- a
    deleted video, a made-private video, or a malformed/wrong ID -- that would
    otherwise only surface as an opaque transcript-fetch error later.

    This checks video existence/visibility, NOT transcript availability (a
    public video can still lack captions -- that's reported separately by the
    ingest step's per-video status field).

    Returns JSON:
        {"video_id": str, "available": bool, "reason": str, "title": str|None, "channel_title": str|None}
    reason is one of: "public", "private", "unlisted", "not_found", or an "api_error: ..." string.
    If the input URL/ID can't be parsed at all, returns {"error": str}.
    """
    video_id = extract_video_id(params.video_url_or_id)
    if not video_id:
        return json.dumps({"error": f"Could not extract a video ID from '{params.video_url_or_id}'"})

    api_key = os.getenv("YT_API_KEY")
    if not api_key:
        return json.dumps({"error": "YT_API_KEY not set in server environment."})

    result = check_video_status(video_id, api_key)
    return json.dumps(result, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Channel scan / ingest (trusted channels only)
# ---------------------------------------------------------------------------

class CheckChannelInput(BaseModel):
    channel: str = Field(..., description="Channel 'name' or display name as it appears in list_channels", min_length=1)
    max_results: int = Field(default=15, description="Max recent videos to scan from the channel", ge=1, le=100)


@mcp.tool(
    name="check_channel_for_new_videos",
    annotations={"title": "Check Channel for New Videos", "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
)
def check_channel_for_new_videos(params: CheckChannelInput) -> str:
    """Scan a configured (trusted) channel's recent uploads and report which videos
    are new (never ingested) vs. already ingested vs. eligible for retry
    (previously failed/blocked). Metadata only -- does NOT fetch transcripts or
    write anything, so it's cheap and safe to call freely.

    Only works for channels already listed in sources.config. Call list_channels
    first to see valid values for 'channel'. Follow up with ingest_channel_videos
    to actually fetch and store the new ones.

    Returns JSON:
        {"channel": str, "new_videos": [...], "retry_eligible": [...], "already_ingested_count": int}
        or {"error": str} for an unknown channel.
    """
    config = load_config()
    entry = find_channel_entry(config, params.channel)
    if not entry:
        known = [c.get("name") for c in config.get("sources", [])]
        return json.dumps({"error": f"Unknown channel '{params.channel}'. Configured channels: {known}"})

    processor = _get_processor()
    channel_name = entry.get("channel_name") or entry.get("name")
    channel_id = entry.get("channel_id")
    if not channel_id:
        channel_id = processor.get_channel_id_from_name(channel_name)
        if not channel_id:
            return json.dumps({"error": f"Could not resolve channel ID for '{channel_name}'"})

    safe = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in channel_name)
    cache_path = str(processor.cache_dir / f"{safe}_cache.json")
    cache = processor.load_cache(cache_path)

    videos = processor.list_videos_from_channel(channel_id, max_results=params.max_results)

    new_videos, retry_eligible, already_ok = [], [], 0
    for v in videos:
        cached = cache.get(v.video_id)
        entry_out = {"video_id": v.video_id, "title": v.title, "published_at": v.published_at, "url": v.url}
        if not cached:
            new_videos.append(entry_out)
        elif cached.get("status") != "ok":
            entry_out["last_status"] = cached.get("status")
            retry_eligible.append(entry_out)
        else:
            already_ok += 1

    return json.dumps(
        {
            "channel": channel_name,
            "new_videos": new_videos,
            "retry_eligible": retry_eligible,
            "already_ingested_count": already_ok,
        },
        indent=2,
        ensure_ascii=False,
    )


class IngestChannelInput(BaseModel):
    channel: str = Field(..., description="Channel 'name' or display name as it appears in list_channels", min_length=1)
    max_videos: Optional[int] = Field(
        default=None,
        description="Max new videos to fetch/embed this call. Defaults to the channel's configured daily_video_cap.",
        ge=1,
        le=50,
    )


@mcp.tool(
    name="ingest_channel_videos",
    annotations={"title": "Fetch, Transcribe, and Embed New Channel Videos", "readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
)
def ingest_channel_videos(params: IngestChannelInput) -> str:
    """Fetch transcripts for new/retry-eligible videos on a configured (trusted)
    channel, chunk them, extract canon facts, and upsert everything into
    ChromaDB. This is the quota-consuming, slower step -- call
    check_channel_for_new_videos first to see what would be fetched.

    Only works for channels already listed in sources.config.

    Returns JSON: {"channel": str, "jsonl_path": str, "stats": {processed, ok, none, blocked, error, chunks_indexed}}
    or {"error": str} for an unknown channel.
    """
    config = load_config()
    entry = find_channel_entry(config, params.channel)
    if not entry:
        known = [c.get("name") for c in config.get("sources", [])]
        return json.dumps({"error": f"Unknown channel '{params.channel}'. Configured channels: {known}"})

    processor = _get_processor()
    channel_name = entry.get("channel_name") or entry.get("name")
    daily_cap = params.max_videos or config.get("daily_video_cap", 5)
    max_results = config.get("max_results_per_channel_scan", 15)
    sleep_s = config.get("sleep_s", 0.6)

    jsonl_path, stats = processor.process_channel(
        channel_name=channel_name,
        channel_id=entry.get("channel_id"),
        daily_cap=daily_cap,
        max_results=max_results,
        sleep_s=sleep_s,
    )

    return json.dumps(
        {"channel": channel_name, "jsonl_path": jsonl_path, "stats": stats},
        indent=2,
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run()
