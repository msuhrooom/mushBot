"""Focused repository adapters around MongoDBManager compatibility methods."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from services.mongodb_manager import MongoDBManager


class SessionRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def get(self, session_id: int) -> dict[str, Any]:
        return await self.mongo.get_session(session_id)

    async def save(self, session_id: int, session: dict[str, Any]) -> bool:
        return await self.mongo.save_session(session_id, session)


class MessageHistoryRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def record(
        self,
        *,
        guild_id: int,
        user_id: int,
        content: str,
        has_image: bool = False,
        has_link: bool = False,
        message_id: Optional[int] = None,
    ) -> bool:
        return await self.mongo.record_message(
            guild_id=guild_id,
            user_id=user_id,
            content=content,
            has_image=has_image,
            has_link=has_link,
            message_id=message_id,
        )

    async def recent(self, guild_id: int, *, minutes: int = 5, limit: int = 50):
        return await self.mongo.get_recent_messages(guild_id, minutes=minutes, limit=limit)


class FeedbackRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def record(
        self,
        *,
        message_id: int,
        guild_id: int,
        bot_reply: str,
        user_reaction: str,
        context: Optional[str] = None,
    ) -> bool:
        return await self.mongo.record_feedback(
            message_id=message_id,
            guild_id=guild_id,
            bot_reply=bot_reply,
            user_reaction=user_reaction,
            context=context,
        )

    async def stats(self, guild_id: Optional[int] = None, *, days: int = 7):
        return await self.mongo.get_feedback_stats(guild_id=guild_id, days=days)


class GuildStatsRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def get(self, guild_id: int) -> dict[str, Any]:
        return await self.mongo.get_guild_stats(guild_id)

    async def update(self, guild_id: int, stats: dict[str, Any]) -> bool:
        return await self.mongo.update_guild_stats(guild_id, stats)


class UserPreferenceRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def get(self, user_id: int) -> dict[str, Any]:
        return await self.mongo.get_user_preference(user_id)

    async def update(self, user_id: int, preferences: dict[str, Any]) -> bool:
        return await self.mongo.update_user_preference(user_id, preferences)


class MemoryRepository:
    def __init__(self, mongo: MongoDBManager) -> None:
        self.mongo = mongo

    async def save(
        self,
        *,
        user_id: int,
        content: str,
        memory_type: str,
        importance: int,
        context: dict[str, Any],
        expires_at: Optional[datetime] = None,
    ) -> bool:
        return await self.mongo.save_memory(
            user_id=user_id,
            content=content,
            memory_type=memory_type,
            importance=importance,
            context=context,
            expires_at=expires_at,
        )

    async def get(self, user_id: int, *, memory_type: Optional[str] = None, limit: int = 10):
        return await self.mongo.get_memories(user_id, memory_type=memory_type, limit=limit)
