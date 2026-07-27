"""
Data models for YouTube transcript processor
"""
from dataclasses import dataclass


@dataclass
class VideoMeta:
    """Video metadata structure"""
    video_id: str
    title: str
    published_at: str
    channel_id: str
    channel_title: str
    url: str
    description: str = ""
