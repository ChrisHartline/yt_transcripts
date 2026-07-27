"""
Read-only query layer over the data produced by YouTubeChannelProcessor.

Deliberately independent of YouTubeChannelProcessor's __init__ (which requires
a YT_API_KEY and loads the embedding model eagerly) so search/list tools can be
served without depending on YouTube API credentials.
"""
import json
import os
from pathlib import Path
from typing import Dict, List, Optional

import chromadb
from chromadb.utils import embedding_functions

from .config import get_chroma_dir, get_output_dir, load_config


def safe_name(channel_name: str) -> str:
    return "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in channel_name)


def find_channel_entry(config: Dict, channel: str) -> Optional[Dict]:
    """Match a channel argument against sources.config by 'name' or 'channel_name' (case-insensitive)."""
    channel_lower = channel.strip().lower()
    for source in config.get("sources", []):
        if source.get("name", "").lower() == channel_lower:
            return source
        if source.get("channel_name", "").lower() == channel_lower:
            return source
    return None


def list_configured_channels() -> List[Dict]:
    config = load_config()
    shared = os.getenv("SHARED_COLLECTIONS", "").lower() == "true"
    result = []
    for source in config.get("sources", []):
        name = source.get("name", "")
        channel_name = source.get("channel_name", "")
        sname = safe_name(channel_name or name)
        result.append({
            "name": name,
            "channel_name": channel_name,
            "channel_id": source.get("channel_id"),
            "raw_collection": "raw_chunks" if shared else f"{sname}_raw",
            "canon_collection": "canon_facts" if shared else f"{sname}_canon",
        })
    return result


class QueryService:
    """Lazily-initialized, shared ChromaDB read client for MCP query tools."""

    _instance: Optional["QueryService"] = None

    def __init__(self):
        chroma_dir = get_chroma_dir()
        embed_model = os.getenv("EMBED_MODEL", "all-MiniLM-L6-v2")
        self.client = chromadb.PersistentClient(path=str(chroma_dir))
        self.embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name=embed_model
        )
        self.shared_collections = os.getenv("SHARED_COLLECTIONS", "").lower() == "true"

    @classmethod
    def instance(cls) -> "QueryService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _get_collection(self, name: str):
        try:
            return self.client.get_collection(name=name, embedding_function=self.embedding_fn)
        except Exception:
            return None

    def _collection_names_for_channel(self, entry: Dict) -> Dict[str, str]:
        if self.shared_collections:
            return {
                "raw": os.getenv("RAW_COLLECTION", "raw_chunks"),
                "canon": os.getenv("CANON_COLLECTION", "canon_facts"),
            }
        sname = safe_name(entry.get("channel_name") or entry.get("name", ""))
        return {"raw": f"{sname}_raw", "canon": f"{sname}_canon"}

    def search(
        self,
        query: str,
        kind: str,
        channel: Optional[str] = None,
        n_results: int = 5,
    ) -> Dict:
        """
        Search 'raw' chunk collections or 'canon' fact collections.

        If channel is None, searches across every configured channel's collection
        and merges results by distance. Returns a dict with either "results" or "error".
        """
        config = load_config()
        channels = config.get("sources", [])

        if channel:
            entry = find_channel_entry(config, channel)
            if not entry:
                known = [c.get("name") for c in channels]
                return {"error": f"Unknown channel '{channel}'. Configured channels: {known}"}
            channels = [entry]

        merged = []
        for entry in channels:
            col_name = self._collection_names_for_channel(entry)[kind]
            col = self._get_collection(col_name)
            if col is None:
                continue
            try:
                res = col.query(query_texts=[query], n_results=n_results)
            except Exception as e:
                continue
            docs = res.get("documents", [[]])[0]
            metas = res.get("metadatas", [[]])[0]
            dists = res.get("distances", [[]])[0]
            for doc, meta, dist in zip(docs, metas, dists):
                merged.append({"text": doc, "metadata": meta, "distance": dist})

        merged.sort(key=lambda r: r["distance"])
        return {"results": merged[:n_results]}

    def get_video_transcript(self, video_id: str) -> Dict:
        """Scan every channel's JSONL output for a matching video_id, return the latest attempt."""
        out_dir = get_output_dir()
        if not out_dir.exists():
            return {"error": "No output data found yet."}

        for jsonl_path in out_dir.glob("*_transcripts.jsonl"):
            match = None
            try:
                with open(jsonl_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        row = json.loads(line)
                        if row.get("video_id") == video_id:
                            match = row
            except Exception:
                continue
            if match:
                return {"video": match}

        return {"error": f"video_id '{video_id}' not found in any processed channel."}

    def list_recent_videos(self, channel: str, limit: int = 10) -> Dict:
        config = load_config()
        entry = find_channel_entry(config, channel)
        if not entry:
            known = [c.get("name") for c in config.get("sources", [])]
            return {"error": f"Unknown channel '{channel}'. Configured channels: {known}"}

        sname = safe_name(entry.get("channel_name") or entry.get("name", ""))
        jsonl_path = get_output_dir() / f"{sname}_transcripts.jsonl"
        if not jsonl_path.exists():
            return {"videos": [], "note": "No videos ingested yet for this channel."}

        rows = []
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rows.append(json.loads(line))

        rows.sort(key=lambda r: r.get("published_at", ""), reverse=True)
        videos = [
            {
                "video_id": r.get("video_id"),
                "title": r.get("title"),
                "published_at": r.get("published_at"),
                "url": r.get("url"),
                "status": r.get("status"),
            }
            for r in rows[:limit]
        ]
        return {"videos": videos}
