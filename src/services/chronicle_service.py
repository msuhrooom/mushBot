"""Group chronicle service — records and retrieves notable server events.

大事记 vs lore 的区别
-------------------
lore   : 词语/梗的含义，是静态定义（"柚子是xxx群成员的昵称"）
chronicle : 时间上发生过的事情（"dyrox不小心删了频道"），有日期，会过期

检索逻辑
--------
与当前消息内容做匹配：
    - 涉及人名出现在消息里 → 高权重 (+8)
    - 关键词重叠 → 中权重 (+3 每个)
    - 时效加成：3天内 +2，7天内 +1

存储
----
MongoDB collection: chronicle_events
没有 MongoDB 时退化为内存列表（重启清空）
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional
from uuid import uuid4

from services.llm_client import LLMClient

logger = logging.getLogger("chronicle_service")

MAX_CHAT_CHARS = 8000   # 每次喂给 LLM 的最大字符数
MAX_LINE_CHARS = 180    # 每条消息最多保留的字符数


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class ChronicleEntry:
    """一条大事记条目。"""

    entry_id: str
    guild_id: int
    event_date: str          # "2026-06-09"，用于 prompt 展示
    description: str         # 自然语言描述，如"dyrox不小心把蘑菇殿频道删了"
    participants: list[str]  # 涉及的人的 display name，用于检索
    keywords: list[str]      # 关键词列表，用于检索
    created_at: datetime = field(default_factory=datetime.utcnow)

    def to_doc(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "guild_id": str(self.guild_id),
            "event_date": self.event_date,
            "description": self.description,
            "participants": self.participants,
            "keywords": self.keywords,
            "created_at": self.created_at,
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "ChronicleEntry":
        return cls(
            entry_id=doc.get("entry_id") or str(doc.get("_id", uuid4().hex[:12])),
            guild_id=int(doc.get("guild_id", 0)),
            event_date=doc.get("event_date", ""),
            description=doc.get("description", ""),
            participants=doc.get("participants", []),
            keywords=doc.get("keywords", []),
            created_at=doc.get("created_at", datetime.utcnow()),
        )

    def format_for_prompt(self) -> str:
        """格式化为 prompt 中的一行，例如 [2026-06-09] dyrox不小心把蘑菇殿频道删了"""
        return f"[{self.event_date}] {self.description}"


# ---------------------------------------------------------------------------
# 仓库
# ---------------------------------------------------------------------------

class ChronicleRepository:
    """持久化大事记条目，支持 MongoDB 和内存两种模式。"""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: list[ChronicleEntry] = []

    @property
    def _enabled(self) -> bool:
        return self.mongo is not None and getattr(self.mongo, "enabled", False)

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.chronicle_events.create_index("entry_id", unique=True)
        await self.mongo.db.chronicle_events.create_index(
            [("guild_id", 1), ("created_at", -1)]
        )
        await self.mongo.db.chronicle_events.create_index(
            [("guild_id", 1), ("event_date", 1)]
        )

    async def insert_many(self, entries: list[ChronicleEntry]) -> list[ChronicleEntry]:
        """批量插入条目，忽略 entry_id 重复错误。"""
        if not entries:
            return []
        if self._enabled:
            docs = [e.to_doc() for e in entries]
            try:
                await self.mongo.db.chronicle_events.insert_many(docs, ordered=False)
            except Exception as exc:
                # ordered=False 下部分插入失败（如重复 entry_id）是正常的
                logger.debug("[chronicle] insert_many partial failure: %s", exc)
            return entries

        self._memory.extend(entries)
        return entries

    async def list_recent(
        self,
        guild_id: int,
        *,
        days: int = 30,
        limit: int = 100,
    ) -> list[ChronicleEntry]:
        """返回最近 N 天的条目，按 created_at 降序。"""
        cutoff = datetime.utcnow() - timedelta(days=days)
        if self._enabled:
            docs = await (
                self.mongo.db.chronicle_events
                .find({"guild_id": str(guild_id), "created_at": {"$gte": cutoff}})
                .sort("created_at", -1)
                .limit(limit)
                .to_list(length=limit)
            )
            return [ChronicleEntry.from_doc(d) for d in docs]

        result = [
            e for e in self._memory
            if e.guild_id == guild_id and e.created_at >= cutoff
        ]
        result.sort(key=lambda e: e.created_at, reverse=True)
        return result[:limit]

    async def list_for_participant(
        self,
        guild_id: int,
        names: list[str],
        *,
        days: int = 90,
        limit: int = 5,
    ) -> list[ChronicleEntry]:
        """返回涉及某人（display name 或别名）的大事记，按时间倒序。

        用于群友档案：把这人参与过的事件喂给 LLM 当素材。匹配在 Python 侧做
        （participants 是数组、名字可能有大小写差异），数据量小，足够。
        """
        wanted = {n.lower() for n in names if n}
        if not wanted:
            return []
        recent = await self.list_recent(guild_id, days=days, limit=200)
        hits = [
            e for e in recent
            if any(p.lower() in wanted for p in e.participants)
        ]
        return hits[:limit]

    async def has_events_for_date(self, guild_id: int, event_date: str) -> bool:
        """检查某天是否已经扫描过（避免重复写入）。"""
        if self._enabled:
            count = await self.mongo.db.chronicle_events.count_documents(
                {"guild_id": str(guild_id), "event_date": event_date}
            )
            return count > 0
        return any(
            e.guild_id == guild_id and e.event_date == event_date
            for e in self._memory
        )


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------

class ChronicleService:
    """大事记服务：负责扫描、存储、检索。"""

    _SCAN_SYSTEM = """你是负责记录群内大事件的编年史员。

给定一段群聊记录，提取这段时间内值得记住的具体事件（3-7条）。

判断标准（满足其一即可）：
- 有具体的人做了具体的事（不是泛泛的聊天）
- 有意外/突发/有趣/罕见的事情发生
- 有人达成/完成/失败某件事
- 有人说了之后可能被群友反复提起的话

不要提取：
- 纯闲聊、问候、日常刷屏
- 没有具体内容的表情/emoji反应
- 机器人的操作或系统消息

输出格式（严格 JSON 数组，不要有任何多余文字）：
[
  {
    "description": "dyrox不小心把蘑菇殿频道删了",
    "participants": ["dyrox"],
    "keywords": ["dyrox", "频道", "蘑菇殿", "删除"]
  }
]

如果没有值得记录的事件，返回空数组 []。"""

    def __init__(
        self,
        repository: ChronicleRepository,
        llm_client: Optional[LLMClient] = None,
    ) -> None:
        self.repository = repository
        self.llm_client = llm_client

    # ------------------------------------------------------------------
    # 扫描
    # ------------------------------------------------------------------

    async def scan_and_store(
        self,
        messages: list[dict],
        guild_id: int,
        event_date: str,
        *,
        force: bool = False,
    ) -> list[ChronicleEntry]:
        """对一天的消息运行 LLM 提取，并存储结果。

        Args:
            messages:   消息列表，每条含 author/content/channel/ts 字段。
            guild_id:   服务器 ID。
            event_date: "2026-06-09" 格式的日期字符串。
            force:      True 则即使该日期已有条目也重新扫描。
        """
        if not messages:
            return []
        if not self.llm_client or not self.llm_client.is_available:
            logger.warning("[chronicle] LLM not available, skipping scan for %s", event_date)
            return []
        if not force and await self.repository.has_events_for_date(guild_id, event_date):
            logger.debug("[chronicle] %s already scanned for guild %s, skipping", event_date, guild_id)
            return []

        extracted = await self._llm_extract(messages, event_date)
        if not extracted:
            return []

        entries = [
            ChronicleEntry(
                entry_id=uuid4().hex[:12],
                guild_id=guild_id,
                event_date=event_date,
                description=item["description"].strip(),
                participants=item.get("participants", []),
                keywords=item.get("keywords", []),
            )
            for item in extracted
            if item.get("description", "").strip()
        ]
        return await self.repository.insert_many(entries)

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------

    async def retrieve(
        self,
        query: str,
        guild_id: int,
        *,
        limit: int = 2,
        lookback_days: int = 30,
    ) -> list[str]:
        """返回与 query 相关的大事记文本列表，用于注入 prompt。"""
        if not query.strip():
            return []

        entries = await self.repository.list_recent(
            guild_id, days=lookback_days, limit=200
        )
        if not entries:
            return []

        query_lower = query.lower()
        scored: list[tuple[float, ChronicleEntry]] = []
        for entry in entries:
            score = self._score(entry, query_lower)
            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda x: -x[0])
        return [e.format_for_prompt() for _, e in scored[:limit]]

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    async def _llm_extract(
        self, messages: list[dict], event_date: str
    ) -> list[dict]:
        lines = []
        for m in messages:
            line = f"[#{m.get('channel', '?')}] {m.get('author', '?')}: {m.get('content', '')}"
            lines.append(line[:MAX_LINE_CHARS])

        chat_log = "\n".join(lines)
        if len(chat_log) > MAX_CHAT_CHARS:
            # 保留最后 MAX_CHAT_CHARS 字符（最近的消息）
            chat_log = chat_log[-MAX_CHAT_CHARS:]

        user_msg = (
            f"日期：{event_date}\n\n"
            f"以下是当天的群聊记录：\n\n{chat_log}\n\n"
            "请提取值得记录的大事件。"
        )
        try:
            raw = await self.llm_client.chat(
                [
                    {"role": "system", "content": self._SCAN_SYSTEM},
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.2,
                max_tokens=1000,
                timeout=60.0,
            )
        except Exception as exc:
            logger.warning("[chronicle] LLM call failed for %s: %s", event_date, exc)
            return []

        return self._parse_llm_output(raw)

    @staticmethod
    def _parse_llm_output(raw: str) -> list[dict]:
        raw = raw.strip()
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        if not m:
            logger.debug("[chronicle] No JSON array in LLM output: %s", raw[:200])
            return []
        try:
            data = json.loads(m.group())
            return [
                item for item in data
                if isinstance(item, dict) and item.get("description")
            ]
        except json.JSONDecodeError:
            logger.warning("[chronicle] JSON parse failed: %s", raw[:200])
            return []

    @staticmethod
    def _score(entry: ChronicleEntry, query_lower: str) -> float:
        score = 0.0

        # 涉及的人名出现在消息里（最高权重）
        for p in entry.participants:
            if p.lower() in query_lower:
                score += 8.0

        # 关键词出现在消息里
        for kw in entry.keywords:
            if kw.lower() in query_lower:
                score += 3.0

        if score == 0.0:
            return 0.0  # 没有任何匹配，直接过滤

        # 时效加成：越新的事件越优先
        age_days = (datetime.utcnow() - entry.created_at).days
        if age_days <= 3:
            score += 2.0
        elif age_days <= 7:
            score += 1.0

        return score
