"""Search tool adapter for one-off chat replies."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Callable, Optional

from chat.knowledge.knowledge_searcher import KnowledgeSearcher

logger = logging.getLogger("search_tool")


@dataclass
class SearchToolResult:
    query: str
    summary: str = ""
    sources: list[str] = field(default_factory=list)
    failed_reason: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.summary and self.sources)

    def format_for_prompt(self) -> str:
        if not self.ok:
            return f"搜索「{self.query}」失败：{self.failed_reason or '没有可靠结果'}"
        source_text = "、".join(self.sources[:3])
        return f"搜索「{self.query}」：{self.summary} 来源：{source_text}"


class SearchToolService:
    """Runs temporary web searches for replies without writing knowledge."""

    def __init__(
        self,
        searcher_factory: Callable[[Optional[int]], KnowledgeSearcher],
        *,
        cache_seconds: int = 60,
    ) -> None:
        self.searcher_factory = searcher_factory
        self.cache_seconds = max(0, cache_seconds)
        self._cache: dict[tuple[Optional[int], str], tuple[datetime, SearchToolResult]] = {}

    async def search_for_reply(
        self,
        query: str,
        guild_id: Optional[int],
    ) -> SearchToolResult:
        query = query.strip()
        if not query:
            return SearchToolResult(query=query, failed_reason="empty_query")

        cache_key = (guild_id, query.lower())
        cached = self._cache.get(cache_key)
        if cached and datetime.utcnow() - cached[0] < timedelta(seconds=self.cache_seconds):
            return cached[1]

        try:
            searcher = self.searcher_factory(guild_id)
            learned = await searcher.learn_topic(query, max_results=5)
        except Exception as exc:
            logger.warning("Search tool failed for %s: %s", query, exc)
            result = SearchToolResult(query=query, failed_reason="search_error")
        else:
            if not learned:
                result = SearchToolResult(query=query, failed_reason="no_reliable_result")
            else:
                result = SearchToolResult(
                    query=query,
                    summary=learned.summary,
                    sources=learned.sources[:5],
                )

        if self.cache_seconds > 0:
            self._cache[cache_key] = (datetime.utcnow(), result)
        return result
