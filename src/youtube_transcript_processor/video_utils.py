"""
Standalone helpers for resolving YouTube video URLs/IDs and checking video status.

Separate from processor.py because these are read-only, cheap operations that
the MCP query layer needs without spinning up a full YouTubeChannelProcessor
(embedding model, ChromaDB client, cache/output dirs, etc.).
"""
import re
from typing import Dict, Optional
from urllib.parse import urlparse, parse_qs

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

_VIDEO_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")


def extract_video_id(url_or_id: str) -> Optional[str]:
    """
    Resolve a bare video ID or any common YouTube URL form to an 11-char video ID.

    Handles: youtube.com/watch?v=, youtu.be/, youtube.com/embed/, youtube.com/shorts/,
    youtube.com/live/, and bare IDs. Returns None if no valid ID can be extracted.
    """
    candidate = url_or_id.strip()

    if _VIDEO_ID_RE.match(candidate):
        return candidate

    parsed = urlparse(candidate)
    host = (parsed.netloc or "").lower().replace("www.", "").replace("m.", "")

    if host == "youtu.be":
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid if _VIDEO_ID_RE.match(vid) else None

    if host in ("youtube.com", "music.youtube.com"):
        if parsed.path == "/watch":
            vid = parse_qs(parsed.query).get("v", [None])[0]
            return vid if vid and _VIDEO_ID_RE.match(vid) else None

        for prefix in ("/embed/", "/shorts/", "/live/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix):].split("/")[0]
                return vid if _VIDEO_ID_RE.match(vid) else None

    return None


def check_video_status(video_id: str, yt_api_key: str) -> Dict:
    """
    Check whether a video actually exists and is publicly viewable via the
    YouTube Data API (part=status,snippet). This catches the "silent failure"
    case where a video was deleted, made private, or the ID was never valid --
    distinct from transcript availability, which is checked separately during ingest.

    Returns a dict:
        {
            "video_id": str,
            "available": bool,       # True only if it exists and is public
            "reason": str,           # "public" | "not_found" | "private" | "unlisted"
            "title": Optional[str],
            "channel_title": Optional[str],
        }
    """
    client = build("youtube", "v3", developerKey=yt_api_key)
    try:
        response = client.videos().list(part="status,snippet", id=video_id).execute()
    except HttpError as e:
        return {
            "video_id": video_id,
            "available": False,
            "reason": f"api_error: {e}",
            "title": None,
            "channel_title": None,
        }

    items = response.get("items", [])
    if not items:
        return {
            "video_id": video_id,
            "available": False,
            "reason": "not_found",
            "title": None,
            "channel_title": None,
        }

    item = items[0]
    privacy = item.get("status", {}).get("privacyStatus", "unknown")
    snippet = item.get("snippet", {})

    return {
        "video_id": video_id,
        "available": privacy == "public",
        "reason": privacy,
        "title": snippet.get("title"),
        "channel_title": snippet.get("channelTitle"),
    }
