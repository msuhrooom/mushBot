"""Relevant memory recall for chat planning."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import re
from typing import Any, Optional

from services.memory_manager import Memory, MemoryManager, MemoryType

logger = logging.getLogger("memory_recall")


PRIVATE_MARKERS = (
    "手机号",
    "电话",
    "微信",
    "qq",
    "地址",
    "住址",
    "身份证",
    "密码",
    "真实姓名",
    "学校",
    "班级",
    "生日",
)


@dataclass
class ScoredMemory:
    score: float
    text: str


class MemoryRecallService:
    """Deterministically retrieves relevant memories for the current speaker."""

    def __init__(self, memory_manager: MemoryManager) -> None:
        self.memory_manager = memory_manager

    async def retrieve(
        self,
        query: str,
        user_id: int,
        guild_id: Optional[int],
        channel_id: Optional[int],
        *,
        limit: int = 3,
    ) -> list[str]:
        if limit <= 0 or not query.strip():
            return []

        memories = await self._candidate_memories(user_id)
        query_terms = set(_terms(query))
        scored: list[ScoredMemory] = []

        for memory in memories:
            if self._is_private(memory.content):
                continue

            score = self._score_memory(memory, query_terms, guild_id, channel_id)
            if score <= 0:
                continue
            scored.append(ScoredMemory(score=score, text=memory.content))

        scored.sort(key=lambda item: (-item.score, item.text.lower()))
        return [item.text for item in scored[:limit]]

    async def _candidate_memories(self, user_id: int) -> list[Memory]:
        memories: list[Memory] = []
        memories.extend(self.memory_manager._stm_cache.get(user_id, []))

        mongo = self.memory_manager.mongo
        if mongo and mongo.enabled:
            try:
                docs = await mongo.get_memories(
                    user_id=user_id,
                    memory_type=MemoryType.LONG_TERM.value,
                    limit=self.memory_manager.MAX_LTM_PER_USER,
                )
                for doc in docs:
                    memories.append(
                        Memory(
                            user_id=user_id,
                            content=doc.get("content", ""),
                            memory_type=MemoryType.LONG_TERM,
                            importance=int(doc.get("importance", 1)),
                            context=doc.get("context", {}),
                            created_at=doc.get("created_at", datetime.utcnow()),
                        )
                    )
            except Exception as exc:
                logger.warning("Failed to load long-term memories for %s: %s", user_id, exc)

        return memories

    def _score_memory(
        self,
        memory: Memory,
        query_terms: set[str],
        guild_id: Optional[int],
        channel_id: Optional[int],
    ) -> float:
        content_terms = set(_terms(memory.content))
        overlap = len(query_terms & content_terms)
        if query_terms and overlap == 0:
            return 0.0

        score = overlap * 4.0
        score += float(memory.importance)

        context = memory.context or {}
        if _same_id(context.get("guild_id"), guild_id):
            score += 2.0
        if _same_id(context.get("channel_id"), channel_id):
            score += 1.0

        age_hours = max(0.0, (datetime.utcnow() - _as_datetime(memory.created_at)).total_seconds() / 3600)
        score += max(0.0, 2.0 - min(age_hours, 48.0) / 24.0)
        return score

    @staticmethod
    def _is_private(text: str) -> bool:
        lowered = text.lower()
        if any(marker.lower() in lowered for marker in PRIVATE_MARKERS):
            return True
        if re.search(r"\b1[3-9]\d{9}\b", text):
            return True
        return bool(re.search(r"\b\d{5,}@qq\.com\b", lowered))


def _terms(text: str) -> list[str]:
    lowered = text.lower()
    terms = re.findall(r"[a-z0-9_!+#.-]+", lowered)
    for span in re.findall(r"[\u4e00-\u9fff]+", lowered):
        if len(span) < 2:
            continue
        for size in range(2, min(6, len(span)) + 1):
            terms.extend(span[i : i + size] for i in range(0, len(span) - size + 1))
    return terms


def _same_id(left: Any, right: Optional[int]) -> bool:
    if left is None or right is None:
        return False
    try:
        return int(left) == int(right)
    except (TypeError, ValueError):
        return False


def _as_datetime(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.utcnow()
