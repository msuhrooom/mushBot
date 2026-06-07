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
        self.ydl_opts_playlist = {
            "format": "bestaudio/best",
            "quiet": True,
            "noplaylist": False,
            "extract_flat": "in_playlist",  # Fast extraction for playlists
        }

    async def resolve(self, query: str) -> Optional[Track]:
        """Resolve a query or URL to a Track with metadata (no stream URL yet)."""
        return await asyncio.to_thread(self._extract, query)
    
    async def get_stream_url(self, webpage_url: str) -> Optional[str]:
        """Get a fresh stream URL for a video (call right before playback)."""
        return await asyncio.to_thread(self._get_stream_url, webpage_url)
    
    async def resolve_playlist(self, url: str) -> list[Track]:
        """Resolve a playlist URL to a list of Tracks."""
        return await asyncio.to_thread(self._extract_playlist, url)

    def _extract(self, query: str) -> Optional[Track]:
        with yt_dlp.YoutubeDL(self.ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
        if not info:
            return None
        if "entries" in info and info["entries"]:
            info = info["entries"][0]
        title = info.get("title") or "Unknown title"
        webpage_url = info.get("webpage_url") or info.get("original_url")
        duration = info.get("duration")
        if not webpage_url:
            return None
        # Store empty string for stream_url - will be fetched fresh before playback
        return Track(title=title, stream_url="", webpage_url=webpage_url, duration=duration)
    
    def _get_stream_url(self, webpage_url: str) -> Optional[str]:
        """Extract just the stream URL from a webpage URL."""
        with yt_dlp.YoutubeDL(self.ydl_opts) as ydl:
            info = ydl.extract_info(webpage_url, download=False)
        if not info:
            return None
        return info.get("url")
    
    def _extract_playlist(self, url: str) -> list[Track]:
        """Extract all tracks from a playlist."""
        tracks = []
        with yt_dlp.YoutubeDL(self.ydl_opts_playlist) as ydl:
            info = ydl.extract_info(url, download=False)
        
        if not info:
            return tracks
        
        # Check if it's a playlist
        if "entries" not in info:
            # Single video, not a playlist
            return tracks
        
        # Process each entry in the playlist
        for entry in info["entries"]:
            if not entry:
                continue
            
            # For flat extraction, we need to get full info
            video_url = entry.get("url") or entry.get("webpage_url") or f"https://www.youtube.com/watch?v={entry.get('id')}"
            
            try:
                # Extract full info for each video
                with yt_dlp.YoutubeDL(self.ydl_opts) as ydl_single:
                    video_info = ydl_single.extract_info(video_url, download=False)
                
                if video_info:
                    title = video_info.get("title") or "Unknown title"
                    webpage_url = video_info.get("webpage_url") or video_url
                    duration = video_info.get("duration")
                    
                    if webpage_url:
                        # Store empty string for stream_url - will be fetched fresh before playback
                        tracks.append(Track(
                            title=title,
                            stream_url="",
                            webpage_url=webpage_url,
                            duration=duration
                        ))
            except Exception as e:
                print(f"[YouTube] Failed to extract {video_url}: {e}")
                continue
        
        return tracks
