"""
Configuration management utilities
"""
import os
import json
from pathlib import Path
from typing import Dict


def get_config_path() -> str:
    """Get configuration file path from environment or default"""
    # Check if we're in a container (Docker) or local development
    if os.getenv("CONFIG_PATH"):
        return os.getenv("CONFIG_PATH")
    # Default to local config for development, container path for Docker
    if os.path.exists("sources.config"):
        return "sources.config"
    return "/app/config/sources.config"


def get_output_dir() -> Path:
    """Get output directory from environment or default"""
    if os.getenv("OUTPUT_DIR"):
        return Path(os.getenv("OUTPUT_DIR"))
    # Default to local output for development, container path for Docker
    if os.path.exists("output") or not os.path.exists("/app"):
        return Path("output")
    return Path("/app/data/output")


def get_cache_dir() -> Path:
    """Get cache directory from environment or default"""
    if os.getenv("CACHE_DIR"):
        return Path(os.getenv("CACHE_DIR"))
    # Default to local cache for development, container path for Docker
    if os.path.exists("cache") or not os.path.exists("/app"):
        return Path("cache")
    return Path("/app/data/cache")


def get_chroma_dir() -> Path:
    """Get ChromaDB directory from environment or default"""
    chroma_dir = os.getenv("CHROMA_DIR")
    if chroma_dir:
        return Path(chroma_dir)
    # Default to output/chromadb if OUTPUT_DIR is set, otherwise use old default
    output_dir = get_output_dir()
    if output_dir != Path("/app/data/output"):  # Custom OUTPUT_DIR was set
        return output_dir / "chromadb"
    # Default to local chromadb for development, container path for Docker
    if os.path.exists("output/chromadb") or not os.path.exists("/app"):
        return Path("output/chromadb")
    return Path("/app/data/chromadb")


def load_config(config_path: str = None) -> Dict:
    """Load configuration from JSON file"""
    if config_path is None:
        config_path = get_config_path()

    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def safe_name(name: str) -> str:
    """Sanitize a string into a filesystem/collection-safe slug."""
    return "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in name)


def source_key(source: Dict) -> str:
    """
    Stable slug identifying a configured channel, used for cache filenames,
    JSONL output filenames, and Chroma collection names.

    Prefers the curated 'name' slug over 'channel_name' (the human display
    name). channel_name is free text ("SciFi Lore Vault" vs "Sci-Fi Lore
    Vault") and sanitizing it can silently produce a different key for what's
    supposed to be the same channel -- which is exactly how this repo ended up
    with two caches for one channel. 'name' is written once, deliberately, and
    doesn't drift.
    """
    name = source.get("name")
    if name:
        return safe_name(name)
    return safe_name(source.get("channel_name", ""))
