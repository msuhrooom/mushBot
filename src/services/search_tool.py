"""Search tool adapter for one-off chat replies.

职责
----
为 SEARCH 决策路径提供「临时性」网络搜索能力：

    BrainPlanner 决策 → SEARCH
        └── AgentRuntime._handle_search
                └── SearchToolService.search_for_reply
                        └── KnowledgeSearcher.learn_topic（底层网络搜索）

"临时性"的含义
--------------
- 搜索结果**不写入知识库**（KnowledgeCandidateService 才负责写入）
- 只用于生成当次回复的上下文，注入到 knowledge_snippets 后即丢弃
- 这与 KnowledgeSearcher 在学习流程里的用法有本质区别

缓存策略
--------
SearchToolService 内部维护一个以 (guild_id, query) 为 key 的内存缓存，
默认 60 秒 TTL（可通过 Config.search_action_cache_seconds 配置）。
同一问题在短时间内被多个用户问到时，避免重复调用外部搜索 API。
缓存是进程内的，Bot 重启后失效。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Callable, Optional

from chat.knowledge.knowledge_searcher import KnowledgeSearcher

logger = logging.getLogger("search_tool")


# ---------------------------------------------------------------------------
# 结果数据结构
# ---------------------------------------------------------------------------

@dataclass
class SearchToolResult:
    """一次搜索的结果，无论成功与否都以此结构返回（不抛异常）。

    字段说明
    --------
    query
        实际使用的搜索词（已清理，可能与用户原始消息不同）。

    summary
        搜索摘要文字，由 KnowledgeSearcher 从搜索结果中提炼而来。
        成功时非空，失败时为空字符串。

    sources
        来源 URL 或标题列表（至多 5 条），成功时非空，失败时为空列表。

    failed_reason
        失败原因代码（见下方），成功时为空字符串：
        - "empty_query"        : 传入了空查询词
        - "search_error"       : KnowledgeSearcher 抛出异常
        - "no_reliable_result" : 搜索完成但没有找到可靠结果
    """
    query: str
    summary: str = ""
    sources: list[str] = field(default_factory=list)
    failed_reason: str = ""

    @property
    def ok(self) -> bool:
        """True 当且仅当搜索成功且有摘要和来源。

        同时检查 summary 和 sources 是因为：
        只有摘要没有来源 → 无法溯源，可信度存疑
        只有来源没有摘要 → 没有提炼，无法直接嵌入 prompt
        """
        return bool(self.summary and self.sources)

    def format_for_prompt(self) -> str:
        """将搜索结果格式化为可直接嵌入 LLM prompt 的字符串。

        成功格式：
            搜索「查询词」：摘要文字 来源：来源1、来源2、来源3

        失败格式：
            搜索「查询词」失败：失败原因（中文）
        """
        if not self.ok:
            return f"搜索「{self.query}」失败：{self.failed_reason or '没有可靠结果'}"
        # 最多展示前 3 个来源，中文顿号分隔
        source_text = "、".join(self.sources[:3])
        return f"搜索「{self.query}」：{self.summary} 来源：{source_text}"


# ---------------------------------------------------------------------------
# 搜索服务
# ---------------------------------------------------------------------------

class SearchToolService:
    """临时网络搜索服务，为 SEARCH 决策路径提供查询能力，不写入知识库。

    与 KnowledgeCandidateService 的区别
    ------------------------------------
    KnowledgeCandidateService：学习流程，搜索后评估风险，写入知识库候选，需人工审核
    SearchToolService         ：临时查询，搜索结果只用于当次回复，不持久化

    线程安全
    --------
    asyncio 单线程模型下 _cache 字典的访问无竞争，无需加锁。

    构造参数
    --------
    searcher_factory: 工厂函数 (guild_id) -> KnowledgeSearcher，
                      支持按 guild 使用不同的搜索配置（如不同 API key 或过滤规则）。
    cache_seconds:    缓存 TTL（秒），0 禁用缓存，默认 60。
    """

    def __init__(
        self,
        searcher_factory: Callable[[Optional[int]], KnowledgeSearcher],
        *,
        cache_seconds: int = 60,
    ) -> None:
        self.searcher_factory = searcher_factory
        self.cache_seconds = max(0, cache_seconds)   # 确保非负
        # 缓存结构：{(guild_id, query_lower): (写入时间, SearchToolResult)}
        self._cache: dict[tuple[Optional[int], str], tuple[datetime, SearchToolResult]] = {}

    async def search_for_reply(
        self,
        query: str,
        guild_id: Optional[int],
    ) -> SearchToolResult:
        """执行一次网络搜索并返回结果（命中缓存时直接返回）。

        执行流程
        --------
        1. 校验 query 非空
        2. 检查缓存（以 guild_id + 小写 query 为 key）
        3. 调用 KnowledgeSearcher.learn_topic 做实际搜索
        4. 构建 SearchToolResult
        5. 写入缓存（如 cache_seconds > 0）

        任何步骤失败都返回带 failed_reason 的 SearchToolResult，不抛异常。

        Args:
            query:    搜索词，通常来自 PlannerDecision.tool_query（planner 提炼后的关键词）。
            guild_id: 消息所在的 guild，传给 searcher_factory 用于隔离。

        Returns:
            SearchToolResult，通过 result.ok 判断是否成功。
        """
        query = query.strip()

        # 空 query 快速返回，不调用任何外部服务
        if not query:
            return SearchToolResult(query=query, failed_reason="empty_query")

        # --- 缓存检查 ---
        # key 用小写 query，避免大小写不同导致缓存失效
        cache_key = (guild_id, query.lower())
        cached = self._cache.get(cache_key)
        if cached and datetime.utcnow() - cached[0] < timedelta(seconds=self.cache_seconds):
            # 缓存命中且未过期，直接返回
            return cached[1]

        # --- 实际搜索 ---
        try:
            # 通过工厂创建 searcher（可能因 guild 不同而配置不同）
            searcher = self.searcher_factory(guild_id)
            # learn_topic 返回 KnowledgeLearnResult 或 None（无结果时）
            learned = await searcher.learn_topic(query, max_results=5)
        except Exception as exc:
            logger.warning("Search tool failed for %s: %s", query, exc)
            result = SearchToolResult(query=query, failed_reason="search_error")
        else:
            if not learned:
                # 搜索正常完成但没有找到可靠结果
                result = SearchToolResult(query=query, failed_reason="no_reliable_result")
            else:
                result = SearchToolResult(
                    query=query,
                    summary=learned.summary,
                    sources=learned.sources[:5],   # 最多保留 5 个来源
                )

        # --- 写入缓存 ---
        # 失败结果也缓存，避免短时间内对同一失败 query 反复请求外部 API
        if self.cache_seconds > 0:
            self._cache[cache_key] = (datetime.utcnow(), result)

        return result
