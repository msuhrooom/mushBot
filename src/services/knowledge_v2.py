"""Knowledge v2 repositories and services.

This module owns the new knowledge collections. It intentionally does not read
legacy ``game_knowledge`` or ``internet_slang`` collections.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import logging
import re
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import uuid4

from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from chat.knowledge.topics import detect_topic

logger = logging.getLogger("knowledge_v2")


class KnowledgeDomain(str, Enum):
    GAME = "game"
    SLANG = "slang"
    GENERAL = "general"


class KnowledgeScope(str, Enum):
    GUILD = "guild"
    GLOBAL = "global"


class CandidateStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class KnowledgeRiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class KnowledgeAutoAction(str, Enum):
    APPROVE = "approve"
    PENDING = "pending"
    DISCARD = "discard"


@dataclass
class KnowledgeRiskAssessment:
    risk_level: str
    action: str
    confidence: float
    reasons: list[str] = field(default_factory=list)
    trusted_sources: list[str] = field(default_factory=list)
    privacy_flags: list[str] = field(default_factory=list)
    detected_domain: str = KnowledgeDomain.GENERAL.value
    detected_category: str = "general"


@dataclass
class KnowledgeEntry:
    keyword: str
    content: str
    domain: str = KnowledgeDomain.GENERAL.value
    category: str = "general"
    scope: str = KnowledgeScope.GUILD.value
    guild_id: Optional[int] = None
    aliases: list[str] = field(default_factory=list)
    source_type: str = "manual"
    sources: list[str] = field(default_factory=list)
    confidence: float = 1.0
    created_by: Optional[int] = None
    entry_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    @property
    def title(self) -> str:
        return f"{self.keyword} ({self.category})" if self.category else self.keyword

    def to_doc(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "scope": self.scope,
            "guild_id": _serialize_id(self.guild_id) if self.guild_id is not None else None,
            "domain": self.domain,
            "category": self.category,
            "keyword": self.keyword.lower(),
            "display_keyword": self.keyword,
            "aliases": [a.lower() for a in self.aliases],
            "display_aliases": self.aliases,
            "content": self.content,
            "source_type": self.source_type,
            "sources": self.sources,
            "confidence": self.confidence,
            "created_by": _serialize_id(self.created_by) if self.created_by is not None else None,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "KnowledgeEntry":
        return cls(
            entry_id=doc.get("entry_id") or str(doc.get("_id") or uuid4().hex),
            scope=doc.get("scope", KnowledgeScope.GUILD.value),
            guild_id=_parse_optional_int(doc.get("guild_id")),
            domain=doc.get("domain", KnowledgeDomain.GENERAL.value),
            category=doc.get("category", "general"),
            keyword=doc.get("display_keyword") or doc.get("keyword", ""),
            aliases=doc.get("display_aliases") or doc.get("aliases", []),
            content=doc.get("content", ""),
            source_type=doc.get("source_type", "manual"),
            sources=doc.get("sources", []),
            confidence=float(doc.get("confidence", 1.0)),
            created_by=_parse_optional_int(doc.get("created_by")),
            created_at=doc.get("created_at", datetime.utcnow()),
            updated_at=doc.get("updated_at", datetime.utcnow()),
        )


@dataclass
class KnowledgeCandidate:
    keyword: str
    summary: str
    guild_id: Optional[int]
    requested_by: Optional[int]
    proposed_domain: str = KnowledgeDomain.GENERAL.value
    proposed_category: str = "general"
    aliases: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    origin_message: str = ""
    confidence: float = 0.6
    status: str = CandidateStatus.PENDING.value
    risk_level: str = KnowledgeRiskLevel.MEDIUM.value
    risk_reasons: list[str] = field(default_factory=list)
    trusted_sources: list[str] = field(default_factory=list)
    privacy_flags: list[str] = field(default_factory=list)
    auto_action: str = KnowledgeAutoAction.PENDING.value
    assessed_at: Optional[datetime] = None
    reviewed_by: Optional[int] = None
    reviewed_at: Optional[datetime] = None
    rejection_reason: str = ""
    candidate_id: str = field(default_factory=lambda: uuid4().hex[:12])
    created_at: datetime = field(default_factory=datetime.utcnow)

    def to_doc(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "guild_id": _serialize_id(self.guild_id) if self.guild_id is not None else None,
            "proposed_domain": self.proposed_domain,
            "proposed_category": self.proposed_category,
            "keyword": self.keyword.lower(),
            "display_keyword": self.keyword,
            "aliases": [a.lower() for a in self.aliases],
            "display_aliases": self.aliases,
            "summary": self.summary,
            "sources": self.sources,
            "origin_message": self.origin_message,
            "requested_by": _serialize_id(self.requested_by) if self.requested_by is not None else None,
            "confidence": self.confidence,
            "status": self.status,
            "risk_level": self.risk_level,
            "risk_reasons": self.risk_reasons,
            "trusted_sources": self.trusted_sources,
            "privacy_flags": self.privacy_flags,
            "auto_action": self.auto_action,
            "assessed_at": self.assessed_at,
            "reviewed_by": _serialize_id(self.reviewed_by) if self.reviewed_by is not None else None,
            "reviewed_at": self.reviewed_at,
            "rejection_reason": self.rejection_reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "KnowledgeCandidate":
        return cls(
            candidate_id=doc.get("candidate_id") or str(doc.get("_id") or uuid4().hex[:12]),
            guild_id=_parse_optional_int(doc.get("guild_id")),
            proposed_domain=doc.get("proposed_domain", KnowledgeDomain.GENERAL.value),
            proposed_category=doc.get("proposed_category", "general"),
            keyword=doc.get("display_keyword") or doc.get("keyword", ""),
            aliases=doc.get("display_aliases") or doc.get("aliases", []),
            summary=doc.get("summary", ""),
            sources=doc.get("sources", []),
            origin_message=doc.get("origin_message", ""),
            requested_by=_parse_optional_int(doc.get("requested_by")),
            confidence=float(doc.get("confidence", 0.6)),
            status=doc.get("status", CandidateStatus.PENDING.value),
            risk_level=doc.get("risk_level", KnowledgeRiskLevel.MEDIUM.value),
            risk_reasons=doc.get("risk_reasons", []),
            trusted_sources=doc.get("trusted_sources", []),
            privacy_flags=doc.get("privacy_flags", []),
            auto_action=doc.get("auto_action", KnowledgeAutoAction.PENDING.value),
            assessed_at=doc.get("assessed_at"),
            reviewed_by=_parse_optional_int(doc.get("reviewed_by")),
            reviewed_at=doc.get("reviewed_at"),
            rejection_reason=doc.get("rejection_reason", ""),
            created_at=doc.get("created_at", datetime.utcnow()),
        )


@dataclass
class KnowledgeSnippet:
    entry_id: str
    title: str
    content: str
    domain: str
    category: str
    source_type: str
    score: int

    def format_for_prompt(self) -> str:
        if self.domain == KnowledgeDomain.GENERAL.value and self.category.lower() == "lore":
            return f"[本群lore] {self.title}: {self.content}"
        return f"{self.title}: {self.content}"


class KnowledgeRiskAssessor:
    """Rule-based risk classifier for automatic learning."""

    DEFAULT_TRUSTED_DOMAINS = (
        "zh.moegirl.org.cn",
        "wiki.biligame.com",
        "fandom.com",
        "wikipedia.org",
        "bilibili.com/read",
    )

    PRIVACY_PATTERNS = (
        "真实姓名",
        "手机号",
        "电话",
        "微信",
        "qq",
        "地址",
        "住址",
        "学校",
        "班级",
        "身份证",
        "生日",
        "女朋友",
        "男朋友",
        "喜欢的人",
        "私聊",
        "密码",
    )
    CASUAL_PATTERNS = (
        "累了",
        "爆了",
        "疯了",
        "想死",
        "绷不住",
        "哈哈",
        "草",
        "笑死",
        "烦死",
        "破防",
    )
    IRRELEVANT_SUMMARY_MARKERS = (
        "不确定",
        "不知道",
        "没找到",
        "没有找到",
        "没有直接提到",
        "没有说",
        "无法确定",
    )

    def __init__(
        self,
        trusted_domains: Optional[tuple[str, ...]] = None,
        min_auto_approve_confidence: float = 0.85,
        auto_approve_low_risk: bool = True,
    ) -> None:
        self.trusted_domains = tuple(
            domain.lower().strip()
            for domain in (trusted_domains or self.DEFAULT_TRUSTED_DOMAINS)
            if domain.strip()
        )
        self.min_auto_approve_confidence = min_auto_approve_confidence
        self.auto_approve_low_risk = auto_approve_low_risk

    def assess(
        self,
        *,
        keyword: str,
        summary: str,
        sources: list[str],
        origin_message: str = "",
        detected_domain: str = KnowledgeDomain.GENERAL.value,
        detected_category: str = "general",
    ) -> KnowledgeRiskAssessment:
        reasons: list[str] = []
        privacy_flags = self._privacy_flags(f"{origin_message}\n{summary}")
        trusted_sources = [source for source in sources if self._is_trusted_source(source)]

        if privacy_flags:
            return KnowledgeRiskAssessment(
                risk_level=KnowledgeRiskLevel.HIGH.value,
                action=KnowledgeAutoAction.DISCARD.value,
                confidence=0.0,
                reasons=["privacy_or_personal_content"],
                trusted_sources=trusted_sources,
                privacy_flags=privacy_flags,
                detected_domain=detected_domain,
                detected_category=detected_category,
            )

        if not sources:
            return self._high(
                "no_sources",
                trusted_sources,
                detected_domain,
                detected_category,
            )

        if self._is_casual_or_joke(origin_message or keyword):
            return self._high(
                "casual_emotion_or_joke",
                trusted_sources,
                detected_domain,
                detected_category,
            )

        if self._bad_summary(summary):
            return self._high(
                "low_quality_or_uncertain_summary",
                trusted_sources,
                detected_domain,
                detected_category,
            )

        if not self._specific_keyword(keyword):
            return self._high(
                "keyword_not_specific",
                trusted_sources,
                detected_domain,
                detected_category,
            )

        confidence = self._confidence(summary, sources, trusted_sources)
        if trusted_sources:
            reasons.append("trusted_source")
        if len(sources) >= 2:
            reasons.append("multiple_sources")
        if len(summary.strip()) >= 20:
            reasons.append("substantive_summary")

        if trusted_sources and confidence >= self.min_auto_approve_confidence:
            return KnowledgeRiskAssessment(
                risk_level=KnowledgeRiskLevel.LOW.value,
                action=(
                    KnowledgeAutoAction.APPROVE.value
                    if self.auto_approve_low_risk
                    else KnowledgeAutoAction.PENDING.value
                ),
                confidence=confidence,
                reasons=reasons or ["low_risk"],
                trusted_sources=trusted_sources,
                privacy_flags=[],
                detected_domain=detected_domain,
                detected_category=detected_category,
            )

        return KnowledgeRiskAssessment(
            risk_level=KnowledgeRiskLevel.MEDIUM.value,
            action=KnowledgeAutoAction.PENDING.value,
            confidence=confidence,
            reasons=reasons or ["needs_review"],
            trusted_sources=trusted_sources,
            privacy_flags=[],
            detected_domain=detected_domain,
            detected_category=detected_category,
        )

    def _high(
        self,
        reason: str,
        trusted_sources: list[str],
        detected_domain: str,
        detected_category: str,
    ) -> KnowledgeRiskAssessment:
        return KnowledgeRiskAssessment(
            risk_level=KnowledgeRiskLevel.HIGH.value,
            action=KnowledgeAutoAction.DISCARD.value,
            confidence=0.0,
            reasons=[reason],
            trusted_sources=trusted_sources,
            privacy_flags=[],
            detected_domain=detected_domain,
            detected_category=detected_category,
        )

    def _is_trusted_source(self, source: str) -> bool:
        parsed = urlparse(source)
        host = parsed.netloc.lower()
        path = parsed.path.lower()
        if not host:
            return False
        for pattern in self.trusted_domains:
            domain, _, path_prefix = pattern.partition("/")
            host_matches = host == domain or host.endswith("." + domain)
            path_matches = not path_prefix or path.startswith("/" + path_prefix)
            if host_matches and path_matches:
                return True
        return False

    def _privacy_flags(self, text: str) -> list[str]:
        text_lower = text.lower()
        flags = [marker for marker in self.PRIVACY_PATTERNS if marker.lower() in text_lower]
        if re.search(r"\b1[3-9]\d{9}\b", text):
            flags.append("phone_number")
        if re.search(r"\b\d{5,}@qq\.com\b", text_lower):
            flags.append("contact_email")
        return flags

    def _is_casual_or_joke(self, text: str) -> bool:
        compact = text.strip()
        if len(compact) <= 8 and any(marker in compact for marker in self.CASUAL_PATTERNS):
            return True
        if re.fullmatch(r"[\W_草哈笑]+", compact):
            return True
        return False

    def _bad_summary(self, summary: str) -> bool:
        if len(summary.strip()) < 12:
            return True
        return any(marker in summary for marker in self.IRRELEVANT_SUMMARY_MARKERS)

    def _specific_keyword(self, keyword: str) -> bool:
        keyword = keyword.strip()
        if len(keyword) < 2 or len(keyword) > 30:
            return False
        common = {"今天", "昨天", "明天", "这个", "那个", "什么", "怎么", "可以", "感觉"}
        return keyword not in common

    def _confidence(
        self,
        summary: str,
        sources: list[str],
        trusted_sources: list[str],
    ) -> float:
        confidence = 0.5
        confidence += min(len(sources), 3) * 0.08
        if trusted_sources:
            confidence += 0.25
        if len(summary.strip()) >= 30:
            confidence += 0.08
        return min(1.0, confidence)


class KnowledgeEntryRepository:
    """Repository for approved v2 knowledge entries."""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: list[KnowledgeEntry] = []

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.knowledge_entries.create_index("entry_id", unique=True)
        await self.mongo.db.knowledge_entries.create_index([("guild_id", 1), ("domain", 1)])
        await self.mongo.db.knowledge_entries.create_index([("guild_id", 1), ("keyword", 1)])
        await self.mongo.db.knowledge_entries.create_index("scope")
        await self.mongo.db.knowledge_entries.create_index("aliases")

    async def upsert(self, entry: KnowledgeEntry) -> KnowledgeEntry:
        entry.updated_at = datetime.utcnow()
        if self._enabled:
            await self.mongo.db.knowledge_entries.update_one(
                {"entry_id": entry.entry_id},
                {"$set": entry.to_doc()},
                upsert=True,
            )
            return entry

        self._memory = [item for item in self._memory if item.entry_id != entry.entry_id]
        self._memory.append(entry)
        return entry

    async def visible_entries(self, guild_id: Optional[int]) -> list[KnowledgeEntry]:
        if self._enabled:
            query = {
                "$or": [
                    {"scope": KnowledgeScope.GLOBAL.value},
                    {"guild_id": _serialize_id(guild_id) if guild_id is not None else None},
                ]
            }
            docs = await self.mongo.db.knowledge_entries.find(query).to_list(length=500)
            return [KnowledgeEntry.from_doc(doc) for doc in docs]

        return [
            entry
            for entry in self._memory
            if entry.scope == KnowledgeScope.GLOBAL.value or entry.guild_id == guild_id
        ]

    async def count_by_source_type(self, guild_id: Optional[int]) -> dict[str, int]:
        entries = await self.visible_entries(guild_id)
        counts: dict[str, int] = {}
        for entry in entries:
            counts[entry.source_type] = counts.get(entry.source_type, 0) + 1
        return counts

    async def find_by_id(self, entry_id: str) -> Optional[KnowledgeEntry]:
        if self._enabled:
            doc = await self.mongo.db.knowledge_entries.find_one({"entry_id": entry_id})
            return KnowledgeEntry.from_doc(doc) if doc else None

        return next((entry for entry in self._memory if entry.entry_id == entry_id), None)

    async def delete_by_keyword(
        self,
        keyword: str,
        guild_id: Optional[int],
        *,
        domain: Optional[str] = None,
    ) -> int:
        keyword_lower = keyword.lower()
        if self._enabled:
            query: dict[str, Any] = {
                "keyword": keyword_lower,
                "guild_id": _serialize_id(guild_id) if guild_id is not None else None,
            }
            if domain:
                query["domain"] = domain
            result = await self.mongo.db.knowledge_entries.delete_many(query)
            return result.deleted_count

        before = len(self._memory)
        self._memory = [
            entry
            for entry in self._memory
            if not (
                entry.keyword.lower() == keyword_lower
                and entry.guild_id == guild_id
                and (domain is None or entry.domain == domain)
            )
        ]
        return before - len(self._memory)

    async def delete_guild(self, guild_id: int) -> int:
        if self._enabled:
            result = await self.mongo.db.knowledge_entries.delete_many(
                {"guild_id": _serialize_id(guild_id)}
            )
            return result.deleted_count

        before = len(self._memory)
        self._memory = [entry for entry in self._memory if entry.guild_id != guild_id]
        return before - len(self._memory)

    async def delete_category(self, guild_id: int, domain: str, category: str) -> int:
        category_lower = category.lower()
        if self._enabled:
            result = await self.mongo.db.knowledge_entries.delete_many(
                {
                    "guild_id": _serialize_id(guild_id),
                    "domain": domain,
                    "category": category_lower,
                }
            )
            return result.deleted_count

        before = len(self._memory)
        self._memory = [
            entry
            for entry in self._memory
            if not (
                entry.guild_id == guild_id
                and entry.domain == domain
                and entry.category.lower() == category_lower
            )
        ]
        return before - len(self._memory)

    async def make_global(self, keyword: str, guild_id: Optional[int], domain: str) -> bool:
        entries = await self.visible_entries(guild_id)
        for entry in entries:
            if (
                entry.keyword.lower() == keyword.lower()
                and entry.guild_id == guild_id
                and entry.domain == domain
            ):
                entry.scope = KnowledgeScope.GLOBAL.value
                entry.guild_id = None
                await self.upsert(entry)
                return True
        return False

    @property
    def _enabled(self) -> bool:
        return bool(self.mongo and self.mongo.enabled)


class KnowledgeCandidateRepository:
    """Repository for pending/reviewed knowledge candidates."""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: list[KnowledgeCandidate] = []

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.knowledge_candidates.create_index("candidate_id", unique=True)
        await self.mongo.db.knowledge_candidates.create_index([("guild_id", 1), ("status", 1)])
        await self.mongo.db.knowledge_candidates.create_index("created_at")

    async def insert(self, candidate: KnowledgeCandidate) -> KnowledgeCandidate:
        if self._enabled:
            await self.mongo.db.knowledge_candidates.update_one(
                {"candidate_id": candidate.candidate_id},
                {"$set": candidate.to_doc()},
                upsert=True,
            )
            return candidate

        self._memory = [item for item in self._memory if item.candidate_id != candidate.candidate_id]
        self._memory.append(candidate)
        return candidate

    async def find_by_id(self, candidate_id: str) -> Optional[KnowledgeCandidate]:
        if self._enabled:
            doc = await self.mongo.db.knowledge_candidates.find_one({"candidate_id": candidate_id})
            return KnowledgeCandidate.from_doc(doc) if doc else None

        return next((c for c in self._memory if c.candidate_id == candidate_id), None)

    async def list_pending(self, guild_id: Optional[int], limit: int = 10) -> list[KnowledgeCandidate]:
        return await self.list_by_status(guild_id, CandidateStatus.PENDING.value, limit=limit)

    async def list_by_status(
        self,
        guild_id: Optional[int],
        status: Optional[str] = None,
        limit: int = 10,
    ) -> list[KnowledgeCandidate]:
        if self._enabled:
            query = {}
            if status:
                query["status"] = status
            if guild_id is not None:
                query["guild_id"] = _serialize_id(guild_id)
            docs = await self.mongo.db.knowledge_candidates.find(query).sort(
                "created_at", -1
            ).limit(limit).to_list(length=limit)
            return [KnowledgeCandidate.from_doc(doc) for doc in docs]

        candidates = [
            c
            for c in self._memory
            if (status is None or c.status == status)
            and (guild_id is None or c.guild_id == guild_id)
        ]
        return sorted(candidates, key=lambda c: c.created_at, reverse=True)[:limit]

    async def list_by_category(
        self,
        guild_id: Optional[int],
        *,
        domain: str,
        category: str,
        status: Optional[str] = None,
        limit: int = 10,
    ) -> list[KnowledgeCandidate]:
        category_lower = category.lower()
        if self._enabled:
            query: dict[str, Any] = {
                "proposed_domain": domain,
                "proposed_category": category_lower,
            }
            if status:
                query["status"] = status
            if guild_id is not None:
                query["guild_id"] = _serialize_id(guild_id)
            docs = await self.mongo.db.knowledge_candidates.find(query).sort(
                "created_at", -1
            ).limit(limit).to_list(length=limit)
            return [KnowledgeCandidate.from_doc(doc) for doc in docs]

        candidates = [
            c
            for c in self._memory
            if c.proposed_domain == domain
            and c.proposed_category.lower() == category_lower
            and (status is None or c.status == status)
            and (guild_id is None or c.guild_id == guild_id)
        ]
        return sorted(candidates, key=lambda c: c.created_at, reverse=True)[:limit]

    async def update(self, candidate: KnowledgeCandidate) -> KnowledgeCandidate:
        return await self.insert(candidate)

    async def delete_by_category(
        self,
        guild_id: int,
        *,
        domain: str,
        category: str,
        status: Optional[str] = None,
    ) -> int:
        category_lower = category.lower()
        if self._enabled:
            query: dict[str, Any] = {
                "guild_id": _serialize_id(guild_id),
                "proposed_domain": domain,
                "proposed_category": category_lower,
            }
            if status:
                query["status"] = status
            result = await self.mongo.db.knowledge_candidates.delete_many(query)
            return result.deleted_count

        before = len(self._memory)
        self._memory = [
            candidate
            for candidate in self._memory
            if not (
                candidate.guild_id == guild_id
                and candidate.proposed_domain == domain
                and candidate.proposed_category.lower() == category_lower
                and (status is None or candidate.status == status)
            )
        ]
        return before - len(self._memory)

    async def delete_guild(self, guild_id: int) -> int:
        if self._enabled:
            result = await self.mongo.db.knowledge_candidates.delete_many(
                {"guild_id": _serialize_id(guild_id)}
            )
            return result.deleted_count

        before = len(self._memory)
        self._memory = [candidate for candidate in self._memory if candidate.guild_id != guild_id]
        return before - len(self._memory)

    async def count_by_status(self, guild_id: Optional[int]) -> dict[str, int]:
        statuses = {status.value: 0 for status in CandidateStatus}
        if self._enabled:
            match: dict[str, Any] = {}
            if guild_id is not None:
                match["guild_id"] = _serialize_id(guild_id)
            pipeline = [
                {"$match": match},
                {"$group": {"_id": "$status", "count": {"$sum": 1}}},
            ]
            docs = await self.mongo.db.knowledge_candidates.aggregate(pipeline).to_list(length=20)
            for doc in docs:
                statuses[doc["_id"]] = doc["count"]
            return statuses

        for candidate in self._memory:
            if guild_id is None or candidate.guild_id == guild_id:
                statuses[candidate.status] = statuses.get(candidate.status, 0) + 1
        return statuses

    @property
    def _enabled(self) -> bool:
        return bool(self.mongo and self.mongo.enabled)


class KnowledgeService:
    """Deterministic retrieval and approved-entry management."""

    def __init__(self, entry_repository: KnowledgeEntryRepository) -> None:
        self.entries = entry_repository

    async def retrieve(
        self,
        query: str,
        guild_id: Optional[int],
        *,
        limit: int = 3,
    ) -> list[KnowledgeSnippet]:
        entries = await self.entries.visible_entries(guild_id)
        scored = [
            (score, entry)
            for entry in entries
            if (score := _score_entry(query, entry)) > 0
        ]
        scored.sort(key=lambda item: (-item[0], item[1].keyword.lower()))
        return [
            KnowledgeSnippet(
                entry_id=entry.entry_id,
                title=entry.title,
                content=entry.content,
                domain=entry.domain,
                category=entry.category,
                source_type=entry.source_type,
                score=score,
            )
            for score, entry in scored[:limit]
        ]

    async def search_entries(
        self,
        query: str,
        guild_id: Optional[int],
        *,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 10,
    ) -> list[KnowledgeEntry]:
        entries = await self.entries.visible_entries(guild_id)
        category_lower = category.lower() if category else None
        filtered = [
            entry
            for entry in entries
            if (domain is None or entry.domain == domain)
            and (category_lower is None or entry.category.lower() == category_lower)
        ]
        scored = [
            (score, entry)
            for entry in filtered
            if (score := _score_entry(query, entry)) > 0
        ]
        scored.sort(key=lambda item: (-item[0], item[1].keyword.lower()))
        return [entry for _, entry in scored[:limit]]

    async def add_manual_entry(
        self,
        *,
        keyword: str,
        content: str,
        domain: str,
        category: str,
        guild_id: Optional[int],
        created_by: Optional[int],
        aliases: Optional[list[str]] = None,
        scope: str = KnowledgeScope.GUILD.value,
        source_type: str = "manual",
        sources: Optional[list[str]] = None,
        confidence: float = 1.0,
    ) -> KnowledgeEntry:
        entry = KnowledgeEntry(
            keyword=keyword,
            content=content,
            domain=domain,
            category=(category or "general").lower(),
            guild_id=None if scope == KnowledgeScope.GLOBAL.value else guild_id,
            aliases=aliases or [],
            scope=scope,
            source_type=source_type,
            sources=sources or [],
            confidence=confidence,
            created_by=created_by,
        )
        return await self.entries.upsert(entry)

    async def stats(self, guild_id: Optional[int]) -> dict[str, Any]:
        entries = await self.entries.visible_entries(guild_id)
        counts = {domain.value: 0 for domain in KnowledgeDomain}
        game_categories: dict[str, int] = {}
        for entry in entries:
            counts[entry.domain] = counts.get(entry.domain, 0) + 1
            if entry.domain == KnowledgeDomain.GAME.value:
                game_categories[entry.category] = game_categories.get(entry.category, 0) + 1
        return {
            "total": len(entries),
            "by_domain": counts,
            "game_categories": game_categories,
        }

    async def list_game_categories(self, guild_id: Optional[int]) -> list[str]:
        entries = await self.entries.visible_entries(guild_id)
        categories = {
            entry.category
            for entry in entries
            if entry.domain == KnowledgeDomain.GAME.value and entry.category
        }
        return sorted(categories)


class KnowledgeCandidateService:
    """Creates and reviews knowledge candidates."""

    def __init__(
        self,
        candidate_repository: KnowledgeCandidateRepository,
        knowledge_service: KnowledgeService,
        searcher_factory=None,
        risk_assessor: Optional[KnowledgeRiskAssessor] = None,
    ) -> None:
        self.candidates = candidate_repository
        self.knowledge_service = knowledge_service
        self.searcher_factory = searcher_factory or (lambda guild_id: KnowledgeSearcher(guild_id=guild_id))
        self.risk_assessor = risk_assessor or KnowledgeRiskAssessor()

    async def create_from_topic(
        self,
        topic: str,
        guild_id: Optional[int],
        requested_by: Optional[int],
        *,
        origin_message: str = "",
    ) -> Optional[KnowledgeCandidate]:
        topic = topic.strip()
        if not topic:
            return None

        searcher = self.searcher_factory(guild_id)
        learned = await searcher.learn_topic(topic, max_results=5)
        if not learned:
            return None

        domain, category = _infer_domain_category(topic)
        candidate = KnowledgeCandidate(
            keyword=topic,
            summary=learned.summary,
            guild_id=guild_id,
            requested_by=requested_by,
            proposed_domain=domain,
            proposed_category=category,
            sources=learned.sources[:5],
            origin_message=origin_message or topic,
            confidence=0.7 if learned.sources else 0.5,
            risk_level=KnowledgeRiskLevel.MEDIUM.value,
            risk_reasons=["explicit_user_requested_learning"],
            auto_action=KnowledgeAutoAction.PENDING.value,
            assessed_at=datetime.utcnow(),
        )
        return await self.candidates.insert(candidate)

    async def create_from_message(
        self,
        message_content: str,
        guild_id: Optional[int],
        user_id: Optional[int],
        *,
        context: Optional[dict[str, Any]] = None,
    ) -> Optional[KnowledgeCandidate]:
        topic = _extract_message_topic(message_content)
        if not topic:
            logger.debug("[AUTO-LEARN] skipped: no learnable topic in message")
            return None

        existing = await self.knowledge_service.retrieve(topic, guild_id, limit=1)
        if existing:
            logger.debug("[AUTO-LEARN] skipped duplicate approved knowledge: %s", topic)
            return None

        domain, category = _infer_domain_category(message_content)
        searcher = self.searcher_factory(guild_id)
        learned = await searcher.learn_topic(topic, max_results=5)
        if not learned:
            logger.debug("[AUTO-LEARN] discarded %s: no search result", topic)
            return None

        assessment = self.risk_assessor.assess(
            keyword=topic,
            summary=learned.summary,
            sources=learned.sources[:5],
            origin_message=message_content,
            detected_domain=domain,
            detected_category=category,
        )
        if assessment.action == KnowledgeAutoAction.DISCARD.value:
            logger.info(
                "[AUTO-LEARN] discarded %s: %s",
                topic,
                ", ".join(assessment.reasons),
            )
            return None

        candidate = KnowledgeCandidate(
            keyword=topic,
            summary=learned.summary,
            guild_id=guild_id,
            requested_by=user_id,
            proposed_domain=assessment.detected_domain,
            proposed_category=assessment.detected_category,
            sources=learned.sources[:5],
            origin_message=message_content,
            confidence=assessment.confidence,
            risk_level=assessment.risk_level,
            risk_reasons=assessment.reasons,
            trusted_sources=assessment.trusted_sources,
            privacy_flags=assessment.privacy_flags,
            auto_action=assessment.action,
            assessed_at=datetime.utcnow(),
        )

        if assessment.action == KnowledgeAutoAction.APPROVE.value:
            candidate.status = CandidateStatus.APPROVED.value
            candidate.reviewed_by = None
            candidate.reviewed_at = datetime.utcnow()
            await self.candidates.insert(candidate)
            await self.knowledge_service.add_manual_entry(
                keyword=candidate.keyword,
                content=candidate.summary,
                domain=candidate.proposed_domain,
                category=candidate.proposed_category,
                guild_id=candidate.guild_id,
                created_by=user_id,
                aliases=candidate.aliases,
                source_type="auto_approved",
                sources=candidate.sources,
                confidence=candidate.confidence,
            )
            logger.info("[AUTO-LEARN] auto-approved %s", topic)
            return candidate

        return await self.candidates.insert(candidate)

    async def approve(
        self,
        candidate_id: str,
        reviewer_id: int,
        *,
        source_type: str = "approved_candidate",
    ) -> Optional[KnowledgeEntry]:
        candidate = await self.candidates.find_by_id(candidate_id)
        if not candidate or candidate.status != CandidateStatus.PENDING.value:
            return None

        entry = await self.knowledge_service.add_manual_entry(
            keyword=candidate.keyword,
            content=candidate.summary,
            domain=candidate.proposed_domain,
            category=candidate.proposed_category,
            guild_id=candidate.guild_id,
            created_by=reviewer_id,
            aliases=candidate.aliases,
            source_type=source_type,
            sources=candidate.sources,
            confidence=candidate.confidence,
        )
        candidate.status = CandidateStatus.APPROVED.value
        candidate.reviewed_by = reviewer_id
        candidate.reviewed_at = datetime.utcnow()
        await self.candidates.update(candidate)
        return entry

    async def reject(self, candidate_id: str, reviewer_id: int, reason: str) -> bool:
        candidate = await self.candidates.find_by_id(candidate_id)
        if not candidate or candidate.status != CandidateStatus.PENDING.value:
            return False
        candidate.status = CandidateStatus.REJECTED.value
        candidate.reviewed_by = reviewer_id
        candidate.reviewed_at = datetime.utcnow()
        candidate.rejection_reason = reason
        await self.candidates.update(candidate)
        return True


def _score_entry(query: str, entry: KnowledgeEntry) -> int:
    query_lower = query.strip().lower()
    if not query_lower:
        return 0

    aliases = [alias.lower() for alias in entry.aliases]
    keyword = entry.keyword.lower()
    haystacks = [
        entry.content.lower(),
        entry.category.lower(),
        entry.domain.lower(),
    ]

    score = 0
    if query_lower == keyword:
        score = 100
    elif query_lower in aliases:
        score = 95
    elif keyword and keyword in query_lower:
        score = 85
    elif any(alias and alias in query_lower for alias in aliases):
        score = 80
    elif query_lower in keyword or any(query_lower in alias for alias in aliases):
        score = 70
    elif any(query_lower in haystack for haystack in haystacks):
        score = 45

    is_lore = entry.domain == KnowledgeDomain.GENERAL.value and entry.category.lower() == "lore"
    if score == 0 and is_lore:
        normalized_query = _normalize_lore_text(query_lower)
        normalized_keyword = _normalize_lore_text(keyword)
        normalized_aliases = [_normalize_lore_text(alias) for alias in aliases]
        if normalized_keyword and normalized_keyword in normalized_query:
            score = 82
        elif any(alias and alias in normalized_query for alias in normalized_aliases):
            score = 78

    if score == 0:
        terms = _terms(query_lower)
        if keyword in terms or any(alias in terms for alias in aliases):
            score = 60
        elif any(term in " ".join(haystacks) for term in terms):
            score = 30

    if score > 0 and is_lore:
        score += 8
    return score


def _terms(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_!+#.-]+|[\u4e00-\u9fff]{2,6}", text.lower())


def _normalize_lore_text(text: str) -> str:
    return re.sub(r"[的了呢啊吧吗嘛呀喔哦哇噢]", "", text.lower())


def _infer_domain_category(topic: str) -> tuple[str, str]:
    topic_info = detect_topic(topic)
    if topic_info:
        _, topic_name, _ = topic_info
        return KnowledgeDomain.GAME.value, topic_name.lower()
    return KnowledgeDomain.GENERAL.value, "general"


def _extract_message_topic(message: str) -> Optional[str]:
    text = message.strip()
    if len(text) < 5:
        return None
    if re.fullmatch(r"[\W_草哈笑]+", text):
        return None

    topic_info = detect_topic(text)
    if topic_info:
        keyword, _, _ = topic_info
        return keyword

    common_words = {
        "今天",
        "昨天",
        "明天",
        "这个",
        "那个",
        "什么",
        "怎么",
        "可以",
        "感觉",
        "终于",
        "已经",
        "现在",
        "不过",
        "但是",
        "所以",
        "真的",
        "好像",
        "就是",
        "而且",
        "没事",
        "看着",
        "喜欢",
        "可爱",
    }
    for term in re.findall(r"[\u4e00-\u9fff]{2,4}", text):
        if term not in common_words and not any(ch.isdigit() for ch in term):
            return term

    latin_terms = re.findall(r"\b[a-zA-Z][a-zA-Z0-9_!+#.-]{2,24}\b", text)
    for term in latin_terms:
        if term.lower() not in {"http", "https", "www", "com"}:
            return term
    return None


def _serialize_id(value: Optional[int]) -> Optional[str]:
    return str(value) if value is not None else None


def _parse_optional_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
