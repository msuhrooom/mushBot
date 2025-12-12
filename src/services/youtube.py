"""yt-dlp helper for resolving YouTube audio streams."""

import asyncio
from typing import Optional

import yt_dlp

from services.player import Track


class YouTubeClient:
    def __init__(self) -> None:
        self.ydl_opts = {
            "format": "bestaudio/best",
            "quiet": True,
            "noplaylist": True,
            "default_search": "ytsearch",
        }

    async def resolve(self, query: str) -> Optional[Track]:
        """Resolve a query or URL to a Track with a direct audio stream URL."""
        return await asyncio.to_thread(self._extract, query)

    def _extract(self, query: str) -> Optional[Track]:
        with yt_dlp.YoutubeDL(self.ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
        if not info:
            return None
        if "entries" in info and info["entries"]:
            info = info["entries"][0]
        stream_url = info.get("url")
        title = info.get("title") or "Unknown title"
        webpage_url = info.get("webpage_url") or info.get("original_url")
        duration = info.get("duration")
        if not stream_url:
            return None
        return Track(title=title, stream_url=stream_url, webpage_url=webpage_url, duration=duration)
