"""Lightweight in-memory music queue manager (stub)."""

from dataclasses import dataclass
from collections import deque
from typing import Deque, Dict


@dataclass
class Track:
    title: str
    stream_url: str
    webpage_url: str | None = None
    duration: int | None = None


class Player:
    def __init__(self) -> None:
        self.queues: Dict[int, Deque[Track]] = {}

    def enqueue(self, guild_id: int, track: Track) -> None:
        queue = self.queues.setdefault(guild_id, deque())
        queue.append(track)

    def next_track(self, guild_id: int) -> Track | None:
        queue = self.queues.get(guild_id)
        if not queue:
            return None
        return queue.popleft()
