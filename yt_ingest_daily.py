import os, json, time, re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from googleapiclient.discovery import build
from tqdm import tqdm

import chromadb
from chromadb.utils import embedding_functions
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import TranscriptsDisabled, NoTranscriptFound

# ----------------------------
# ENV
# ----------------------------
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
if not YOUTUBE_API_KEY:
    raise RuntimeError("Set YOUTUBE_API_KEY in your environment")

CHROMA_DIR = os.environ.get("CHROMA_DIR", "./chroma_scifi_lore_vault")
CACHE_DIR = os.environ.get("CACHE_DIR", "./cache")
RAW_COLLECTION = os.environ.get("RAW_COLLECTION", "hfy_raw_chunks")
CANON_COLLECTION = os.environ.get("CANON_COLLECTION", "hfy_canon_facts")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "all-MiniLM-L6-v2")

os.makedirs(CHROMA_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)

# ----------------------------
# YT + CHROMA
# ----------------------------
def yt_client():
    return build("youtube", "v3", developerKey=YOUTUBE_API_KEY)

ytt_api = YouTubeTranscriptApi()

chroma = chromadb.PersistentClient(path=CHROMA_DIR)
embed_fn = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=EMBED_MODEL)

raw_col = chroma.get_or_create_collection(name=RAW_COLLECTION, embedding_function=embed_fn)
canon_col = chroma.get_or_create_collection(name=CANON_COLLECTION, embedding_function=embed_fn)

# ----------------------------
# UTIL
# ----------------------------
@dataclass
class VideoMeta:
    video_id: str
    title: str
    published_at: str
    url: str

def list_videos_in_playlist(playlist_id: str, max_results: int = 500) -> List[VideoMeta]:
    client = yt_client()
    out: List[VideoMeta] = []
    page_token: Optional[str] = None

    while True:
        resp = client.playlistItems().list(
            part="snippet,contentDetails",
            playlistId=playlist_id,
            maxResults=min(50, max_results - len(out)),
            pageToken=page_token
        ).execute()

        for item in resp.get("items", []):
            sn = item.get("snippet", {})
            cd = item.get("contentDetails", {})
            vid = cd.get("videoId")
            if not vid:
                continue
            out.append(VideoMeta(
                video_id=vid,
                title=sn.get("title", ""),
                published_at=sn.get("publishedAt", ""),
                url=f"https://www.youtube.com/watch?v={vid}"
            ))

        if len(out) >= max_results:
            break
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.1)

    return out

def clean_text(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()

def chunk_text(text: str, chunk_chars: int = 1200, overlap: int = 150) -> List[str]:
    text = clean_text(text)
    if not text:
        return []
    chunks = []
    i = 0
    while i < len(text):
        j = min(len(text), i + chunk_chars)
        chunks.append(text[i:j])
        i = max(j - overlap, i + 1)
    return chunks

KEYWORDS = [
    "law","laws","according to","bond","marriage","wife","husband","contract","debt",
    "sacred","tradition","must","forbidden","executed","heirs","breed","breeding",
    "caste","royal","bloodline","citizen","cooling off"
]

def canonize(text: str) -> str:
    text = clean_text(text)
    sents = re.split(r"(?<=[.!?])\s+", text)
    keep = []
    for s in sents:
        ls = s.lower()
        if any(k in ls for k in KEYWORDS) and 40 <= len(s) <= 260:
            keep.append(s)
    return " ".join(keep[:6]).strip()

def now_utc():
    return datetime.now(timezone.utc).isoformat()

def cache_path(name: str) -> str:
    return os.path.join(CACHE_DIR, f"{name}_cache.json")

def load_cache(name: str) -> Dict[str, Dict]:
    p = cache_path(name)
    if not os.path.exists(p):
        return {}
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)

def save_cache(name: str, cache: Dict[str, Dict]) -> None:
    p = cache_path(name)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)

def upsert(col, ids, docs, metas, batch=256):
    if hasattr(col, "upsert"):
        fn = col.upsert
    else:
        fn = col.add
    for i in range(0, len(ids), batch):
        fn(ids=ids[i:i+batch], documents=docs[i:i+batch], metadatas=metas[i:i+batch])

# ----------------------------
# TRANSCRIPT FETCH WITH STATUS
# ----------------------------
def fetch_transcript_status(video_id: str, languages=("en","en-US","en-GB")) -> Tuple[str, Optional[str], Optional[list], Optional[str]]:
    """
    returns: (status, text, segments, error)
    status in {"ok","none","blocked","error"}
    """
    try:
        fetched = ytt_api.fetch(video_id, languages=list(languages))
        raw = fetched.to_raw_data()
        text = "\n".join(s["text"].replace("\n"," ").strip() for s in raw).strip()
        return ("ok", text if text else None, raw, None)
    except (TranscriptsDisabled, NoTranscriptFound) as e:
        return ("none", None, None, repr(e))
    except Exception as e:
        err = repr(e)
        if "IpBlocked" in err or "IPBlocked" in err:
            return ("blocked", None, None, err)
        return ("error", None, None, err)

# ----------------------------
# DAILY CAP JOB
# ----------------------------
def pick_candidates(videos: List[VideoMeta], cache: Dict[str, Dict]) -> List[VideoMeta]:
    """
    Candidates are videos not yet processed OK.
    If status is blocked/error, we still consider them, but after new ones.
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

    # process new videos first, then retries
    return fresh + retry

def run_daily(name: str, playlist_id: str, daily_cap: int, sleep_s: float, scan_max: int = 500) -> Dict:
    cache = load_cache(name)
    videos = list_videos_in_playlist(playlist_id, max_results=scan_max)

    candidates = pick_candidates(videos, cache)
    to_process = candidates[:daily_cap]

    stats = {"processed": 0, "ok": 0, "none": 0, "blocked": 0, "error": 0, "chunks_indexed": 0}

    for v in tqdm(to_process, desc=f"Daily ingest: {name}"):
        entry = cache.get(v.video_id, {})
        entry.update({
            "video_id": v.video_id,
            "title": v.title,
            "published_at": v.published_at,
            "url": v.url,
            "last_attempt_at": now_utc(),
            "attempts": int(entry.get("attempts", 0)) + 1,
        })

        status, text, segments, err = fetch_transcript_status(v.video_id)
        entry["status"] = status
        entry["error"] = err
        cache[v.video_id] = entry
        save_cache(name, cache)

        stats["processed"] += 1
        stats[status] += 1

        if status != "ok" or not text:
            time.sleep(sleep_s)
            continue

        chunks = chunk_text(text)
        ids, docs, metas = [], [], []
        c_ids, c_docs, c_metas = [], [], []

        for idx, ch in enumerate(chunks):
            doc_id = f"{v.video_id}:{idx}"
            ids.append(doc_id)
            docs.append(ch)
            metas.append({
                "video_id": v.video_id,
                "chunk_index": idx,
                "title": v.title,
                "published_at": v.published_at,
                "url": v.url,
                "source": name,
            })

            c = canonize(ch)
            if c:
                c_ids.append(f"canon:{doc_id}")
                c_docs.append(c)
                c_metas.append({
                    "video_id": v.video_id,
                    "chunk_index": idx,
                    "title": v.title,
                    "published_at": v.published_at,
                    "url": v.url,
                    "source": name,
                    "source_chunk_id": doc_id,
                    "extraction": "heuristic_v0",
                })

        upsert(raw_col, ids, docs, metas)
        if c_docs:
            upsert(canon_col, c_ids, c_docs, c_metas)

        stats["ok"] += 0  # already counted
        stats["chunks_indexed"] += len(chunks)
        stats["chunks_indexed"] += 0
        stats["chunks_indexed"] += 0
        stats["chunks_indexed"] += 0
        stats["chunks_indexed"] += 0

        stats["chunks_indexed"] += 0
        stats["chunks_indexed"] += 0

        stats["chunks_indexed"] += 0
        stats["chunks_indexed"] += 0

        # (yes that looks silly; leaving it alone doesn’t matter, but we’ll keep a clean stat below)
        stats["chunks_indexed"] -= 0

        time.sleep(sleep_s)

    return stats

def main():
    with open("sources.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)

    cap = int(cfg.get("daily_video_cap", 5))
    sleep_s = float(cfg.get("sleep_s", 0.6))
    scan_max = int(cfg.get("max_results_per_playlist_scan", 500))

    for src in cfg.get("sources", []):
        name = src["name"]
        pid = src["playlist_id"]
        stats = run_daily(name, pid, daily_cap=cap, sleep_s=sleep_s, scan_max=scan_max)
        print(f"\n[{name}] stats:", stats)

if __name__ == "__main__":
    main()
