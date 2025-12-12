"""Minimal yt-dlp wrapper stub."""

from services.player import Track


class YouTubeClient:
    def search(self, query: str) -> Track:
        """Stub search that returns a placeholder track."""
        return Track(title=f"Result for '{query}'", url=None)
