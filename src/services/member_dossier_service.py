"""Member dossier service — 给每个活跃群友维护一份"菇菇眼里的他/她"档案。

这是什么
--------
chronicle 记的是"发生过的事"，lore 记的是"词/梗的含义"，dossier 记的是"人"：
对某个群友，菇菇积累出一份印象——它觉得这人是什么样、有哪些梗/身份、和它的关系
亲不亲。`!wiki @某人` 能看，（Phase 2）菇菇平时聊天时也会瞥一眼这份印象。

怎么攒出来的
-----------
**增量**而不是每次从零重写：每晚扫前一天的发言，把"已有印象 + 昨天的新发言 +
这人相关的大事记 + 菇菇记得的事"一起喂给 LLM，让它**更新**这份印象。观察到的
消息数累加，confidence 随之增长。新人一开始档案很薄（confidence 低），多攒几晚
就丰满了。

职责拆分
--------
本模块只放"纯逻辑 + LLM 生成 + 存取"（可单测、无 discord 依赖）：
    - generate_or_update : 把一批输入合成/更新成一份档案并入库
    - get / get_one_liner: 取档案（后者给 Phase 2 的 brain 注入用）
扫频道历史、定时、命令都在 cogs/member_dossier.py。

存储
----
MongoDB collection: member_dossiers，唯一键 (guild_id, user_id)。
没有 MongoDB 时退化为内存列表（重启清空）。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from services.llm_client import LLMClient

logger = logging.getLogger("member_dossier")

# confidence 在观察到这么多条消息后到顶（1.0）
_CONFIDENCE_FULL_AT = 60.0
# 关系档位（从生到熟）
_RELATIONSHIPS = ("stranger", "acquaintance", "friend", "close")
# 喂给 LLM 的输入上限，控成本
_MAX_RECENT_LINES = 60
_MAX_REFERENCE_LINES = 25     # 别人提到ta的话，喂多少条给 LLM 发现别名
_MAX_LINE_CHARS = 200
_MAX_ALIASES = 8              # 一份档案最多留多少别名
# brain 注入护栏：印象太薄（观察不够）就先不喂给 brain，免得拿不准的判断影响回复
_ONE_LINER_MIN_CONFIDENCE = 0.15      # ≈ 观察满 9 条发言
# one_liner 内存缓存 TTL：brain 每条消息都来取，靠它避免每条都查库
_ONE_LINER_CACHE_TTL = 600.0


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class MemberDossier:
    """一份群友档案（菇菇视角）。"""

    guild_id: int
    user_id: int
    display_name: str
    impression: str = ""              # 菇菇视角的几句话印象（档案正文）
    facts: list[str] = field(default_factory=list)       # 短标签：兴趣/梗/身份/关系
    one_liner: str = ""               # 一句话印象（≤20字），给 brain 注入用
    relationship: str = "stranger"    # stranger|acquaintance|friend|close
    aliases: list[str] = field(default_factory=list)     # 别名/曾用名，便于检索
    chronicle_refs: list[str] = field(default_factory=list)  # 相关大事记快照
    observed_messages: int = 0        # 累计观察到的发言条数（跨多晚累加）
    confidence: float = 0.0           # 0-1，随 observed_messages 增长
    first_seen: datetime = field(default_factory=datetime.utcnow)
    last_active: datetime = field(default_factory=datetime.utcnow)
    generated_at: datetime = field(default_factory=datetime.utcnow)

    def to_doc(self) -> dict[str, Any]:
        return {
            "guild_id": str(self.guild_id),
            "user_id": str(self.user_id),
            "display_name": self.display_name,
            "impression": self.impression,
            "facts": self.facts,
            "one_liner": self.one_liner,
            "relationship": self.relationship,
            "aliases": self.aliases,
            "chronicle_refs": self.chronicle_refs,
            "observed_messages": self.observed_messages,
            "confidence": self.confidence,
            "first_seen": self.first_seen,
            "last_active": self.last_active,
            "generated_at": self.generated_at,
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "MemberDossier":
        return cls(
            guild_id=int(doc.get("guild_id", 0)),
            user_id=int(doc.get("user_id", 0)),
            display_name=doc.get("display_name", ""),
            impression=doc.get("impression", ""),
            facts=list(doc.get("facts", [])),
            one_liner=doc.get("one_liner", ""),
            relationship=doc.get("relationship", "stranger"),
            aliases=list(doc.get("aliases", [])),
            chronicle_refs=list(doc.get("chronicle_refs", [])),
            observed_messages=int(doc.get("observed_messages", 0) or 0),
            confidence=float(doc.get("confidence", 0.0) or 0.0),
            first_seen=doc.get("first_seen", datetime.utcnow()),
            last_active=doc.get("last_active", datetime.utcnow()),
            generated_at=doc.get("generated_at", datetime.utcnow()),
        )

    def format_for_display(self, chronicles: Optional[list[str]] = None) -> str:
        """渲染成 `!wiki` 输出的可读文本。

        chronicles 给定时用它（cog 在展示时现查的"全部相关大事记"），否则退回
        档案里存的快照 chronicle_refs。不在这里截断——长了交给 cog 分页。
        """
        chrons = chronicles if chronicles is not None else self.chronicle_refs
        lines = [f"📔 **{self.display_name}** 的群友档案"]
        if self.one_liner:
            lines.append(f"> {self.one_liner}")
        if self.aliases:
            lines.append(f"又名：{'、'.join(self.aliases)}")
        lines.append("")
        if self.impression:
            lines.append(self.impression)
        if self.facts:
            lines.append("")
            lines.append("🏷 " + " · ".join(self.facts[:10]))
        rel_cn = {
            "stranger": "还不太熟", "acquaintance": "脸熟",
            "friend": "朋友", "close": "老熟人",
        }.get(self.relationship, self.relationship)
        meta = f"关系：{rel_cn}｜观察 {self.observed_messages} 条发言"
        if chrons:
            lines.append("")
            lines.append(f"📖 相关大事记（{len(chrons)}）")
            for ref in chrons:
                lines.append(f"• {ref}")
        lines.append("")
        lines.append(f"_{meta}_")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# 仓库
# ---------------------------------------------------------------------------

class MemberDossierRepository:
    """持久化群友档案，支持 MongoDB 和内存两种模式。唯一键 (guild_id, user_id)。"""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: dict[tuple[int, int], MemberDossier] = {}

    @property
    def _enabled(self) -> bool:
        return self.mongo is not None and getattr(self.mongo, "enabled", False)

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.member_dossiers.create_index(
            [("guild_id", 1), ("user_id", 1)], unique=True
        )
        await self.mongo.db.member_dossiers.create_index(
            [("guild_id", 1), ("last_active", -1)]
        )

    async def get(self, guild_id: int, user_id: int) -> Optional[MemberDossier]:
        if self._enabled:
            doc = await self.mongo.db.member_dossiers.find_one(
                {"guild_id": str(guild_id), "user_id": str(user_id)}
            )
            return MemberDossier.from_doc(doc) if doc else None
        return self._memory.get((guild_id, user_id))

    async def upsert(self, dossier: MemberDossier) -> MemberDossier:
        if self._enabled:
            await self.mongo.db.member_dossiers.replace_one(
                {"guild_id": str(dossier.guild_id), "user_id": str(dossier.user_id)},
                dossier.to_doc(),
                upsert=True,
            )
        else:
            self._memory[(dossier.guild_id, dossier.user_id)] = dossier
        return dossier

    async def list_for_guild(
        self, guild_id: int, *, limit: int = 30
    ) -> list[MemberDossier]:
        """按最近活跃降序列出本群档案（供 !wiki_list 之类）。"""
        if self._enabled:
            docs = await (
                self.mongo.db.member_dossiers
                .find({"guild_id": str(guild_id)})
                .sort("last_active", -1)
                .limit(limit)
                .to_list(length=limit)
            )
            return [MemberDossier.from_doc(d) for d in docs]
        result = [d for (g, _), d in self._memory.items() if g == guild_id]
        result.sort(key=lambda d: d.last_active, reverse=True)
        return result[:limit]

    async def delete(self, guild_id: int, user_id: int) -> bool:
        if self._enabled:
            res = await self.mongo.db.member_dossiers.delete_one(
                {"guild_id": str(guild_id), "user_id": str(user_id)}
            )
            return res.deleted_count > 0
        return self._memory.pop((guild_id, user_id), None) is not None


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------

class MemberDossierService:
    """群友档案服务：增量合成、存取。"""

    _SYSTEM = """你在帮群聊机器人「菇菇」维护一份"群友档案"。\
基于菇菇的视角，把【已有印象】和【最新发言】等线索综合起来，更新对这个群友的印象。

要求：
- impression：2-4 句，菇菇第一人称视角的印象，亲切、可以吐槽，但**不刻薄、不人身攻击**。\
写这个人大概是什么样的人、在群里什么画风。只写有依据的，别编。
- facts：3-8 个短标签（每个 2-10 字），如兴趣/梗/身份/口头禅/和其他群友的关系。
- one_liner：一句话概括（≤20 字），菇菇平时聊天瞥一眼用，要抓住这人最鲜明的特点。
- relationship：菇菇和这人的熟悉度，从 stranger / acquaintance / friend / close 里选一个\
（参考已有关系和互动多少，别轻易跳到 close）。
- aliases：别人对这个人的称呼/外号。**只从【别人提到ta】的话里发现**——看看其他群友\
喊ta什么（昵称、外号、简称等），每个 2-8 字、去掉 @ 和标点。只收明显就是在叫这个人的，\
拿不准就不收。把【已有别名】里仍然合理的一并保留。没有就给空数组。

已有印象可能为空（新人）。信息很少时就老实写得简短、别硬编。
严格输出 JSON（不要多余文字）：
{
  "impression": "……",
  "facts": ["…", "…"],
  "one_liner": "……",
  "relationship": "stranger|acquaintance|friend|close",
  "aliases": ["…"]
}"""

    def __init__(
        self,
        repository: MemberDossierRepository,
        *,
        llm_client: Optional[LLMClient] = None,
    ) -> None:
        self.repository = repository
        self.llm_client = llm_client
        # (guild_id, user_id) -> (expiry_monotonic, one_liner_or_None)
        self._one_liner_cache: dict[tuple[int, int], tuple[float, Optional[str]]] = {}

    # ------------------------------------------------------------------
    # 取
    # ------------------------------------------------------------------

    async def get(self, guild_id: int, user_id: int) -> Optional[MemberDossier]:
        return await self.repository.get(guild_id, user_id)

    async def get_one_liner(self, guild_id: int, user_id: int) -> Optional[str]:
        """给 brain 注入用：取这人的一句话印象。

        没有档案 / 没写 one_liner / 印象还太薄（confidence 不够）→ None。
        带 TTL 内存缓存：brain 每条消息都会来取，缓存避免每条都查库。
        """
        key = (guild_id, user_id)
        now = time.monotonic()
        cached = self._one_liner_cache.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]

        dossier = await self.repository.get(guild_id, user_id)
        if (
            not dossier
            or not dossier.one_liner
            or dossier.confidence < _ONE_LINER_MIN_CONFIDENCE
        ):
            result: Optional[str] = None
        else:
            result = dossier.one_liner
        self._one_liner_cache[key] = (now + _ONE_LINER_CACHE_TTL, result)
        return result

    # ------------------------------------------------------------------
    # 合成 / 更新
    # ------------------------------------------------------------------

    async def generate_or_update(
        self,
        *,
        guild_id: int,
        user_id: int,
        display_name: str,
        recent_lines: list[str],
        chronicles: Optional[list[str]] = None,
        ltm_facts: Optional[list[str]] = None,
        reference_lines: Optional[list[str]] = None,
        now: Optional[datetime] = None,
    ) -> Optional[MemberDossier]:
        """把一批输入合成/更新成一份档案并入库。

        recent_lines   : 这人最近的发言（每条一行，已去命令/空白）。
        chronicles     : 这人相关的大事记文本（可空）。
        ltm_facts      : 菇菇对这人的长期记忆碎片（可空）。
        reference_lines: 别人提到ta时说的话，用来发现别人对ta的称呼/外号（可空）。
        无 LLM / 无发言 → 不动，返回 None。
        """
        if not self.llm_client or not self.llm_client.is_available:
            logger.debug("[dossier] no llm, skip %s", user_id)
            return None
        recent_lines = [ln.strip() for ln in recent_lines if ln and ln.strip()]
        if not recent_lines:
            return None

        now = now or datetime.utcnow()
        existing = await self.repository.get(guild_id, user_id)

        try:
            data = await self._llm_synthesize(
                display_name=display_name,
                recent_lines=recent_lines,
                chronicles=chronicles or [],
                ltm_facts=ltm_facts or [],
                reference_lines=reference_lines or [],
                existing=existing,
            )
        except Exception as exc:
            logger.warning("[dossier] LLM synth failed for %s: %s", user_id, exc)
            return None

        impression = (data.get("impression") or "").strip()
        if not impression:
            return None
        facts = [str(f).strip() for f in data.get("facts", []) if str(f).strip()][:10]
        one_liner = (data.get("one_liner") or "").strip()[:40]
        relationship = (data.get("relationship") or "").strip().lower()
        if relationship not in _RELATIONSHIPS:
            relationship = existing.relationship if existing else "stranger"
        discovered_aliases = [str(a).strip() for a in data.get("aliases", []) if str(a).strip()]

        observed = (existing.observed_messages if existing else 0) + len(recent_lines)
        dossier = MemberDossier(
            guild_id=guild_id,
            user_id=user_id,
            display_name=display_name,
            impression=impression,
            facts=facts,
            one_liner=one_liner,
            relationship=relationship,
            aliases=self._merge_aliases(existing, display_name, discovered_aliases),
            chronicle_refs=(chronicles or [])[:5],
            observed_messages=observed,
            confidence=min(1.0, observed / _CONFIDENCE_FULL_AT),
            first_seen=existing.first_seen if existing else now,
            last_active=now,
            generated_at=now,
        )
        await self.repository.upsert(dossier)
        # 刷新缓存：新印象立刻对 brain 生效（薄印象仍按 confidence 门挡住）
        self._one_liner_cache[(guild_id, user_id)] = (
            time.monotonic() + _ONE_LINER_CACHE_TTL,
            one_liner if dossier.confidence >= _ONE_LINER_MIN_CONFIDENCE and one_liner else None,
        )
        logger.info(
            "[dossier] updated %s (%s) | obs=%d conf=%.2f rel=%s",
            display_name, user_id, observed, dossier.confidence, relationship,
        )
        return dossier

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    @staticmethod
    def _merge_aliases(
        existing: Optional[MemberDossier],
        display_name: str,
        discovered: Optional[list[str]] = None,
    ) -> list[str]:
        """合并别名：已有别名 + 曾用名 + 本轮从别人那儿发现的称呼（去重、保序、限量）。"""
        names: list[str] = list(existing.aliases) if existing else []
        if existing and existing.display_name and existing.display_name != display_name:
            names.append(existing.display_name)
        if discovered:
            names.extend(discovered)
        seen: set[str] = set()
        out: list[str] = []
        for n in names:
            n = (n or "").strip()
            if n and n != display_name and n not in seen:
                seen.add(n)
                out.append(n)
        return out[:_MAX_ALIASES]

    async def _llm_synthesize(
        self,
        *,
        display_name: str,
        recent_lines: list[str],
        chronicles: list[str],
        ltm_facts: list[str],
        reference_lines: list[str],
        existing: Optional[MemberDossier],
    ) -> dict[str, Any]:
        lines = [ln[:_MAX_LINE_CHARS] for ln in recent_lines[-_MAX_RECENT_LINES:]]
        parts = [f"群友：{display_name}"]
        if existing and existing.impression:
            parts.append(f"\n【已有印象】\n{existing.impression}")
        if existing and existing.facts:
            parts.append(f"\n【已知标签】{' / '.join(existing.facts)}")
        if existing and existing.aliases:
            parts.append(f"\n【已有别名】{' / '.join(existing.aliases)}")
        if existing and existing.relationship:
            parts.append(f"\n【目前关系】{existing.relationship}")
        if ltm_facts:
            parts.append("\n【菇菇记得的事】\n" + "\n".join(f"- {f}" for f in ltm_facts[:8]))
        if chronicles:
            parts.append("\n【相关大事记】\n" + "\n".join(f"- {c}" for c in chronicles[:5]))
        if reference_lines:
            refs = [r[:_MAX_LINE_CHARS] for r in reference_lines[-_MAX_REFERENCE_LINES:]]
            parts.append(
                "\n【别人提到ta时说的话】（用来发现别人对ta的称呼/外号）\n"
                + "\n".join(f"- {r}" for r in refs)
            )
        parts.append("\n【最近发言】\n" + "\n".join(lines))
        parts.append("\n请综合以上更新这份档案，按格式输出 JSON。")
        user_prompt = "\n".join(parts)

        return await self.llm_client.json_chat(
            [
                {"role": "system", "content": self._SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            schema_name="member_dossier",
            temperature=0.6,
            max_tokens=500,
            timeout=40.0,
        )
