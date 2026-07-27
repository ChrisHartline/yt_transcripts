"""
YouTube Transcript Processor Package

A reusable package for processing YouTube channel transcripts,
extracting embeddings, and storing them in ChromaDB.
"""

from .processor import YouTubeChannelProcessor
from .models import VideoMeta

__version__ = "0.1.0"
__all__ = ["YouTubeChannelProcessor", "VideoMeta"]
