"""
YouTube Channel Transcript Processor with ChromaDB Integration

Retrieves videos from YouTube channels, fetches transcripts, and stores
embeddings in ChromaDB. Supports scheduled execution and daily video caps.
Features: dual collections (raw + canon), retry logic, IP block detection, and upsert support.
"""
import dotenv
dotenv.load_dotenv()    
import os
import json
import time
import re
import schedule
import logging
from datetime import datetime, timezone, time as dt_time
from typing import Dict, List, Optional, Tuple
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from tqdm import tqdm
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import TranscriptsDisabled, NoTranscriptFound
import chromadb
from chromadb.utils import embedding_functions

from .models import VideoMeta
from .config import (
    get_config_path,
    get_output_dir,
    get_cache_dir,
    get_chroma_dir,
    load_config,
    safe_name,
    source_key,
)

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class YouTubeChannelProcessor:
    """Main processor for YouTube channel transcripts"""
    
    # Keywords for canon fact extraction
    CANON_KEYWORDS = [
        "law", "laws", "according to", "bond", "marriage", "wife", "husband", "contract", "debt",
        "sacred", "tradition", "must", "forbidden", "executed", "heirs", "breed", "breeding",
        "caste", "royal", "bloodline", "citizen", "cooling off"
    ]
    
    def __init__(self, config_path: str = None, yt_api_key: str = None):
        """
        Initialize the processor
        
        Args:
            config_path: Path to configuration JSON file (default: from CONFIG_PATH env or /app/config/sources.config)
            yt_api_key: YouTube Data API v3 key (or set YT_API_KEY env var)
        """
        self.config_path = config_path or get_config_path()
        self.config = load_config(self.config_path)
        self.yt_api_key = yt_api_key or os.getenv("YT_API_KEY")
        if not self.yt_api_key:
            raise ValueError("YouTube API key required. Set YT_API_KEY env var or pass to constructor.")
        
        # Setup directories using configurable paths
        self.out_dir = get_output_dir()
        self.cache_dir = get_cache_dir()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        
        # Initialize YouTube Transcript API
        self.ytt_api = YouTubeTranscriptApi()
        
        # Initialize ChromaDB
        chroma_dir = get_chroma_dir()
        chroma_dir.mkdir(parents=True, exist_ok=True)
        embed_model = os.getenv("EMBED_MODEL", "all-MiniLM-L6-v2")
        
        self.chroma_client = chromadb.PersistentClient(path=str(chroma_dir))
        self.embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name=embed_model
        )
        
        # Collection naming strategy
        # If SHARED_COLLECTIONS env var is set, use shared collections for all channels
        # Otherwise, create per-channel collections
        self.shared_collections = os.getenv("SHARED_COLLECTIONS", "").lower() == "true"
        
        if self.shared_collections:
            # Shared collections for all channels
            raw_collection_name = os.getenv("RAW_COLLECTION", "raw_chunks")
            canon_collection_name = os.getenv("CANON_COLLECTION", "canon_facts")
            
            self.raw_collection = self.chroma_client.get_or_create_collection(
                name=raw_collection_name,
                embedding_function=self.embedding_fn
            )
            self.canon_collection = self.chroma_client.get_or_create_collection(
                name=canon_collection_name,
                embedding_function=self.embedding_fn
            )
            
            logger.info(f"Using shared collections: {raw_collection_name}, {canon_collection_name}")
        else:
            # Collections will be created per-channel
            logger.info("Using per-channel collections (collections created dynamically per channel)")
        
        logger.info(f"Initialized processor with output directory: {self.out_dir}")
        logger.info(f"Cache directory: {self.cache_dir}")
        logger.info(f"ChromaDB directory: {chroma_dir}")
    
    def _get_youtube_client(self):
        """Get YouTube Data API client"""
        return build("youtube", "v3", developerKey=self.yt_api_key)
    
    def get_channel_id_from_name(self, channel_name: str) -> Optional[str]:
        """
        Resolve channel ID from a channel's handle (preferred, exact) or
        display name (fallback, fuzzy).

        Args:
            channel_name: Channel handle (e.g. "@SciFiLoreVault") or display name

        Returns:
            Channel ID or None if not found
        """
        client = self._get_youtube_client()

        # forHandle is an exact lookup against a channel's @handle -- unlike
        # search, it can't silently match the wrong channel. Try it first,
        # whether or not the caller included the leading "@".
        handle = channel_name if channel_name.startswith("@") else f"@{channel_name}"
        try:
            handle_response = client.channels().list(part="id", forHandle=handle).execute()
            if handle_response.get("items"):
                channel_id = handle_response["items"][0]["id"]
                logger.info(f"Found channel ID {channel_id} for handle '{handle}'")
                return channel_id
        except HttpError as e:
            logger.debug(f"forHandle lookup failed for '{handle}': {e}")

        logger.warning(
            f"No exact handle match for '{channel_name}' -- falling back to fuzzy "
            f"channel search. This can silently match the WRONG channel with a "
            f"similar name; prefer setting channel_id explicitly in sources.config."
        )
        try:
            # Fuzzy text search (handles arbitrary display names/usernames, but
            # is NOT an exact match -- use only as a last resort).
            search_response = client.search().list(
                q=channel_name,
                type="channel",
                part="id",
                maxResults=1
            ).execute()

            if search_response.get("items"):
                channel_id = search_response["items"][0]["id"]["channelId"]
                logger.info(f"Found channel ID {channel_id} for '{channel_name}' via fuzzy search")
                return channel_id

            # Try channels.list with forUsername if channel_name looks like username
            if not channel_name.startswith("UC") and not "/" in channel_name:
                channels_response = client.channels().list(
                    part="id",
                    forUsername=channel_name,
                    maxResults=1
                ).execute()

                if channels_response.get("items"):
                    channel_id = channels_response["items"][0]["id"]
                    logger.info(f"Found channel ID {channel_id} for username '{channel_name}'")
                    return channel_id

            logger.warning(f"Could not find channel ID for '{channel_name}'")
            return None

        except HttpError as e:
            logger.error(f"Error searching for channel '{channel_name}': {e}")
            return None
    
    def list_videos_from_channel(
        self, 
        channel_id: str, 
        max_results: int = 500,
        order: str = "date"
    ) -> List[VideoMeta]:
        """
        List videos from a YouTube channel
        
        Args:
            channel_id: YouTube channel ID
            max_results: Maximum number of videos to retrieve
            order: Order of results (date, rating, viewCount, etc.)
            
        Returns:
            List of VideoMeta objects
        """
        client = self._get_youtube_client()
        videos = []
        page_token = None
        
        # Get channel info
        try:
            channel_response = client.channels().list(
                part="snippet",
                id=channel_id
            ).execute()
            
            if not channel_response.get("items"):
                logger.error(f"Channel {channel_id} not found")
                return []
            
            channel_title = channel_response["items"][0]["snippet"]["title"]
            logger.info(f"Fetching videos from channel: {channel_title}")
            
        except HttpError as e:
            logger.error(f"Error fetching channel info: {e}")
            channel_title = "Unknown"
        
        while len(videos) < max_results:
            try:
                # Get uploads playlist ID
                if not page_token:
                    channels_response = client.channels().list(
                        part="contentDetails",
                        id=channel_id
                    ).execute()
                    
                    if not channels_response.get("items"):
                        break
                    
                    uploads_playlist_id = channels_response["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
                
                # List videos from uploads playlist
                playlist_response = client.playlistItems().list(
                    part="snippet,contentDetails",
                    playlistId=uploads_playlist_id,
                    maxResults=min(50, max_results - len(videos)),
                    pageToken=page_token
                ).execute()
                
                for item in playlist_response.get("items", []):
                    snippet = item.get("snippet", {})
                    content_details = item.get("contentDetails", {})
                    video_id = content_details.get("videoId")
                    
                    if not video_id:
                        continue
                    
                    videos.append(VideoMeta(
                        video_id=video_id,
                        title=snippet.get("title", ""),
                        published_at=snippet.get("publishedAt", ""),
                        channel_id=channel_id,
                        channel_title=channel_title,
                        url=f"https://www.youtube.com/watch?v={video_id}",
                        description=snippet.get("description", "")
                    ))
                
                page_token = playlist_response.get("nextPageToken")
                if not page_token or len(videos) >= max_results:
                    break
                
                time.sleep(0.1)  # Rate limiting
                
            except HttpError as e:
                logger.error(f"Error fetching videos: {e}")
                break
        
        logger.info(f"Retrieved {len(videos)} videos from channel (requested up to {max_results})")
        if len(videos) < max_results:
            logger.info(f"Note: Channel may have fewer videos than requested, or API returned fewer results")
        return videos[:max_results]
    
    def fetch_transcript_status(
        self, 
        video_id: str, 
        languages: Tuple[str, ...] = ("en", "en-US", "en-GB")
    ) -> Tuple[str, Optional[str], Optional[list], Optional[str]]:
        """
        Fetch transcript for a video with status tracking
        
        Args:
            video_id: YouTube video ID
            languages: Preferred languages in order
            
        Returns:
            Tuple of (status, text, segments, error)
            status in {"ok", "none", "blocked", "error"}
        """
        try:
            fetched = self.ytt_api.fetch(video_id, languages=list(languages))
            raw = fetched.to_raw_data()
            # Join segments and clean text
            text = "\n".join(s["text"].replace("\n", " ").strip() for s in raw).strip()
            text = self.clean_text(text) if text else None
            return ("ok", text if text else None, raw, None)
        except (TranscriptsDisabled, NoTranscriptFound) as e:
            return ("none", None, None, repr(e))
        except Exception as e:
            err = repr(e)
            if "IpBlocked" in err or "IPBlocked" in err:
                return ("blocked", None, None, err)
            return ("error", None, None, err)
    
    def clean_text(self, text: str) -> str:
        """
        Normalize and clean text
        
        - Normalize whitespace
        - Fix common transcription artifacts
        - Remove special control characters
        """
        if not text:
            return ""
        
        # Normalize whitespace
        text = re.sub(r"\s+", " ", text)
        
        # Fix common transcription artifacts
        text = re.sub(r"\b(letun|let'un)\b", "let's", text, flags=re.IGNORECASE)
        text = re.sub(r"\bies's\b", "eyes", text, flags=re.IGNORECASE)
        text = re.sub(r"\bkn\b", "known", text, flags=re.IGNORECASE)
        text = re.sub(r"\bkns\b", "known", text, flags=re.IGNORECASE)
        
        # Remove control characters except newlines (which are already normalized)
        text = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]", "", text)
        
        # Clean up excessive punctuation
        text = re.sub(r"\.{3,}", "...", text)  # Multiple dots to ellipsis
        
        return text.strip()
    
    def chunk_text(self, text: str, chunk_chars: int = 1200, overlap: int = 150) -> List[str]:
        """Split text into overlapping chunks"""
        text = self.clean_text(text)
        if not text:
            return []
        
        chunks = []
        i = 0
        while i < len(text):
            j = min(len(text), i + chunk_chars)
            chunks.append(text[i:j])
            i = max(j - overlap, i + 1)
        
        return chunks
    
    def canonize(self, text: str) -> str:
        """
        Extract canon facts from text using keyword heuristics
        
        Args:
            text: Text to extract facts from
            
        Returns:
            Extracted facts string
        """
        text = self.clean_text(text)
        sents = re.split(r"(?<=[.!?])\s+", text)
        keep = []
        for s in sents:
            ls = s.lower()
            if any(k in ls for k in self.CANON_KEYWORDS) and 40 <= len(s) <= 260:
                keep.append(s)
        return " ".join(keep[:6]).strip()
    
    def now_utc(self) -> str:
        """Get current UTC time as ISO string"""
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    
    def load_cache(self, cache_path: str) -> Dict[str, Dict]:
        """Load processed videos cache"""
        if not os.path.exists(cache_path):
            return {}
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Error loading cache: {e}")
            return {}
    
    def save_cache(self, cache_path: str, cache: Dict[str, Dict]) -> None:
        """Save processed videos cache"""
        tmp_path = cache_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, cache_path)
        except Exception as e:
            logger.error(f"Error saving cache: {e}")
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
    
    def append_to_jsonl(self, path: str, row: Dict) -> None:
        """
        Append a single row to JSONL file (append mode)
        
        Note: This will append even if the video_id already exists in the file.
        Each processing attempt creates a new entry, useful for tracking retry history.
        """
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    
    def video_exists_in_jsonl(self, path: str, video_id: str) -> bool:
        """Check if a video_id already exists in the JSONL file"""
        if not os.path.exists(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        data = json.loads(line)
                        if data.get("video_id") == video_id:
                            return True
        except Exception:
            # If we can't read, assume it doesn't exist
            pass
        return False
    
    def get_processed_videos_today(self, cache_path: str) -> int:
        """Count how many videos were processed today"""
        cache = self.load_cache(cache_path)
        today = datetime.now(timezone.utc).date().isoformat()
        
        count = 0
        for video_data in cache.values():
            fetched_at = video_data.get("fetched_at", "")
            last_attempt = video_data.get("last_attempt_at", "")
            # Count if processed today (either fetched_at or last_attempt_at)
            if fetched_at.startswith(today) or last_attempt.startswith(today):
                count += 1
        
        return count
    
    def pick_candidates(
        self, 
        videos: List[VideoMeta], 
        cache: Dict[str, Dict]
    ) -> List[VideoMeta]:
        """
        Select candidates for processing with retry logic
        
        Candidates are videos not yet processed OK.
        If status is blocked/error, we still consider them, but after new ones.
        
        Args:
            videos: List of videos to consider
            cache: Cache of processed videos
            
        Returns:
            List of candidate videos (fresh first, then retries)
        """
        fresh = []
        retry = []
        
        for v in videos:
            c = cache.get(v.video_id)
            if not c:
                fresh.append(v)
            else:
                status = c.get("status")
                if status != "ok":
                    retry.append(v)
        
        # Process new videos first, then retries
        return fresh + retry
    
    def upsert(self, col, ids: List[str], docs: List[str], metas: List[Dict], batch: int = 256):
        """
        Upsert documents to ChromaDB collection (with fallback to add)
        
        Args:
            col: ChromaDB collection
            ids: List of document IDs
            docs: List of document texts
            metas: List of metadata dicts
            batch: Batch size for operations
        """
        if hasattr(col, "upsert"):
            fn = col.upsert
        else:
            fn = col.add
        
        for i in range(0, len(ids), batch):
            fn(
                ids=ids[i:i+batch],
                documents=docs[i:i+batch],
                metadatas=metas[i:i+batch]
            )
    
    def process_channel(
        self,
        channel_name: str,
        channel_id: Optional[str] = None,
        key: Optional[str] = None,
        daily_cap: int = 5,
        max_results: int = 500,
        sleep_s: float = 0.6
    ) -> Tuple[str, Dict]:
        """
        Process a YouTube channel and generate JSONL output

        Args:
            channel_name: Display name for the channel (for logging, and as a
                fallback for file naming / ID resolution if 'key'/'channel_id'
                aren't given)
            channel_id: Channel ID (resolved from channel_name if not provided --
                resolution is best-effort and can be wrong; pass this explicitly
                whenever possible)
            key: Stable slug for cache/output/collection naming (e.g. from
                sources.config's 'name' field via source_key()). Falls back to
                a sanitized channel_name if not given.
            daily_cap: Maximum videos to process per day
            max_results: Maximum videos to consider from channel
            sleep_s: Sleep time between API calls

        Returns:
            Tuple of (jsonl_path, stats_dict)
        """
        # Resolve channel ID if not provided
        if not channel_id:
            channel_id = self.get_channel_id_from_name(channel_name)
            if not channel_id:
                raise ValueError(f"Could not resolve channel ID for '{channel_name}'")

        # Setup file paths -- keyed by the stable slug, not the free-text display
        # name, so a display-name spelling change can never orphan/duplicate data.
        name_key = key or safe_name(channel_name)
        cache_path = str(self.cache_dir / f"{name_key}_cache.json")
        jsonl_path = str(self.out_dir / f"{name_key}_transcripts.jsonl")
        
        # Load cache and check daily cap
        cache = self.load_cache(cache_path)
        processed_today = self.get_processed_videos_today(cache_path)
        
        if processed_today >= daily_cap:
            logger.info(f"Daily cap ({daily_cap}) already reached for {channel_name}. Skipping.")
            return (jsonl_path, {"processed": 0, "ok": 0, "none": 0, "blocked": 0, "error": 0, "chunks_indexed": 0})
        
        remaining_cap = daily_cap - processed_today
        logger.info(f"Processing up to {remaining_cap} new videos for {channel_name} (already processed {processed_today} today)")
        
        # Get videos from channel
        videos = self.list_videos_from_channel(channel_id, max_results=max_results)
        
        if not videos:
            logger.warning(f"No videos found for channel {channel_name}")
            return (jsonl_path, {"processed": 0, "ok": 0, "none": 0, "blocked": 0, "error": 0, "chunks_indexed": 0})
        
        # Pick candidates with retry logic
        candidates = self.pick_candidates(videos, cache)
        logger.info(f"Found {len(candidates)} candidate videos (out of {len(videos)} total videos)")
        if len(candidates) == 0 and len(videos) > 0:
            logger.info("All videos are already processed (status='ok' in cache). To reprocess, delete cache entries or change status.")
        to_process = candidates[:remaining_cap]
        
        stats = {
            "processed": 0,
            "ok": 0,
            "none": 0,
            "blocked": 0,
            "error": 0,
            "chunks_indexed": 0
        }
        
        for v in tqdm(to_process, desc=f"Processing {channel_name}"):
            entry = cache.get(v.video_id, {})
            entry.update({
                "video_id": v.video_id,
                "title": v.title,
                "published_at": v.published_at,
                "channel_id": v.channel_id,
                "channel_title": v.channel_title,
                "url": v.url,
                "description": v.description,
                "last_attempt_at": self.now_utc(),
                "attempts": int(entry.get("attempts", 0)) + 1,
            })
            
            # Fetch transcript with status
            status, text, segments, err = self.fetch_transcript_status(v.video_id)
            entry["status"] = status
            entry["error"] = err
            
            # Prepare row for JSONL
            row = {
                "video_id": v.video_id,
                "title": v.title,
                "published_at": v.published_at,
                "channel_id": v.channel_id,
                "channel_title": v.channel_title,
                "url": v.url,
                "description": v.description,
                "fetched_at": self.now_utc(),
                "status": status,
                "text": text,
                "segments": segments,
                "error": err,
                "attempts": entry["attempts"]
            }
            
            # Update cache and save
            cache[v.video_id] = entry
            
            # Only append to JSONL if video doesn't already exist (prevents duplicates)
            # Note: Retry attempts will NOT create duplicate entries
            if not self.video_exists_in_jsonl(jsonl_path, v.video_id):
                self.append_to_jsonl(jsonl_path, row)
            
            self.save_cache(cache_path, cache)
            
            stats["processed"] += 1
            stats[status] += 1
            
            # Only process and store if transcript is OK
            if status != "ok" or not text:
                time.sleep(sleep_s)
                continue
            
            # Chunk text and prepare for ChromaDB
            chunks = self.chunk_text(text)
            ids, docs, metas = [], [], []
            c_ids, c_docs, c_metas = [], [], []
            
            for idx, ch in enumerate(chunks):
                doc_id = f"{v.video_id}:{idx}"
                ids.append(doc_id)
                docs.append(ch)
                metas.append({
                    "video_id": v.video_id,
                    "chunk_index": str(idx),
                    "title": v.title,
                    "published_at": v.published_at,
                    "url": v.url,
                    "channel_title": v.channel_title,
                    "source": name_key,
                })

                # Extract canon facts
                canon_text = self.canonize(ch)
                if canon_text:
                    c_ids.append(f"canon:{doc_id}")
                    c_docs.append(canon_text)
                    c_metas.append({
                        "video_id": v.video_id,
                        "chunk_index": str(idx),
                        "title": v.title,
                        "published_at": v.published_at,
                        "url": v.url,
                        "channel_title": v.channel_title,
                        "source": name_key,
                        "source_chunk_id": doc_id,
                        "extraction": "heuristic_v0",
                    })
            
            # Get or create per-channel collections (or use shared)
            if self.shared_collections:
                raw_col = self.raw_collection
                canon_col = self.canon_collection
            else:
                # Create per-channel collections
                raw_col_name = f"{name_key}_raw"
                canon_col_name = f"{name_key}_canon"
                
                raw_col = self.chroma_client.get_or_create_collection(
                    name=raw_col_name,
                    embedding_function=self.embedding_fn
                )
                canon_col = self.chroma_client.get_or_create_collection(
                    name=canon_col_name,
                    embedding_function=self.embedding_fn
                )
            
            # Upsert to ChromaDB
            if ids:
                self.upsert(raw_col, ids, docs, metas)
                stats["chunks_indexed"] += len(chunks)
            
            if c_ids:
                self.upsert(canon_col, c_ids, c_docs, c_metas)
            
            time.sleep(sleep_s)
        
        logger.info(f"Completed processing. Stats: {stats}")
        return (jsonl_path, stats)
    
    def run_scheduled(self):
        """Run scheduled processing for all configured channels"""
        logger.info("Starting scheduled processing")
        
        sources = self.config.get("sources", [])
        daily_cap = self.config.get("daily_video_cap", 5)
        max_results = self.config.get("max_results_per_channel_scan", 500)
        sleep_s = self.config.get("sleep_s", 0.6)
        
        for source in sources:
            channel_name = source.get("channel_name") or source.get("name", "")
            channel_id = source.get("channel_id")

            if not channel_name:
                logger.warning(f"Skipping source without channel_name: {source}")
                continue

            try:
                logger.info(f"Processing channel: {channel_name}")
                jsonl_path, stats = self.process_channel(
                    channel_name=channel_name,
                    channel_id=channel_id,
                    key=source_key(source),
                    daily_cap=daily_cap,
                    max_results=max_results,
                    sleep_s=sleep_s
                )
                logger.info(f"Completed processing. Output: {jsonl_path}")
                logger.info(f"Stats: {stats}")
            except Exception as e:
                logger.error(f"Error processing channel {channel_name}: {e}", exc_info=True)
    
    def start_scheduler(self):
        """Start the scheduler to run at configured time"""
        run_time_str = self.config.get("run_time_local", "10:00")
        
        try:
            hour, minute = map(int, run_time_str.split(":"))
            run_time = dt_time(hour, minute)
        except (ValueError, AttributeError):
            logger.error(f"Invalid time format: {run_time_str}. Expected HH:MM")
            return
        
        schedule.every().day.at(run_time_str).do(self.run_scheduled)
        
        logger.info(f"Scheduler started. Will run daily at {run_time_str}")
        
        # Run immediately if it's past the scheduled time today
        now = datetime.now().time()
        if now >= run_time:
            logger.info("Running immediately as scheduled time has passed today")
            self.run_scheduled()
        
        # Keep running
        while True:
            schedule.run_pending()
            time.sleep(60)  # Check every minute
