"""Unit tests for Knowledge v2 services."""

import asyncio
import importlib.util
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.knowledge.knowledge_searcher import Knowledge
from config import Config
from services.app_services import build_app_services
from services.knowledge_v2 import (
    CandidateStatus,
    KnowledgeCandidate,
    KnowledgeAutoAction,
    KnowledgeCandidateService,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgeEntryRepository,
    KnowledgeRiskAssessor,
    KnowledgeRiskLevel,
    KnowledgeScope,
    KnowledgeService,
    KnowledgeCandidateRepository,
)
from services.llm_client import LLMClient
from services.mongodb_manager import MongoDBManager

knowledge_admin_path = os.path.join(
    ROOT,
    "src",
    "cogs",
    "knowledge_admin.py",
)
knowledge_admin_spec = importlib.util.spec_from_file_location(
    "knowledge_admin_test_module",
    knowledge_admin_path,
)
knowledge_admin_module = importlib.util.module_from_spec(knowledge_admin_spec)
assert knowledge_admin_spec and knowledge_admin_spec.loader
knowledge_admin_spec.loader.exec_module(knowledge_admin_module)
KnowledgeAdminCog = knowledge_admin_module.KnowledgeAdminCog


class FakeSearcher:
    def __init__(self, summary: str | None = None, sources: list[str] | None = None):
        self.summary = summary
        self.sources = sources

    async def learn_topic(self, topic: str, max_results: int = 5):
        if topic == "missing":
            return None
        return Knowledge(
            topic=topic,
            summary=self.summary or f"{topic} 的可靠摘要",
            sources=self.sources if self.sources is not None else ["https://example.test/source"],
            raw_results=[],
        )


class FakeContext:
    def __init__(self, *, admin: bool = True, guild_id: int = 10):
        self.guild = SimpleNamespace(id=guild_id, name="Test Guild")
        self.author = SimpleNamespace(
            id=99 if admin else 123,
            guild_permissions=SimpleNamespace(administrator=admin),
        )
        self.sent = []

    async def send(self, content=None, *, embed=None, file=None):
        self.sent.append({"content": content, "embed": embed, "file": file})


def build_test_cog():
    cfg = Config(token="test", prefix="!", default_lang="en")
    cog = KnowledgeAdminCog(bot=None, cfg=cfg)
    entry_repo = KnowledgeEntryRepository()
    candidate_repo = KnowledgeCandidateRepository()
    service = KnowledgeService(entry_repo)
    candidate_service = KnowledgeCandidateService(
        candidate_repo,
        service,
        searcher_factory=lambda guild_id: FakeSearcher(),
    )
    cog.entry_repo = entry_repo
    cog.candidate_repo = candidate_repo
    cog.knowledge_service = service
    cog.candidate_service = candidate_service
    return cog, entry_repo, candidate_repo, service, candidate_service


async def test_retrieval_scope_and_ranking():
    entry_repo = KnowledgeEntryRepository()
    service = KnowledgeService(entry_repo)

    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="白系",
            aliases=["white song"],
            content="舞萌相关曲目",
            domain=KnowledgeDomain.GAME.value,
            category="舞萌dx",
            guild_id=1,
        )
    )
    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="白系攻略",
            content="包含白系的长文本",
            domain=KnowledgeDomain.GAME.value,
            category="舞萌dx",
            guild_id=1,
        )
    )
    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="globalterm",
            content="全局知识",
            domain=KnowledgeDomain.GENERAL.value,
            category="general",
            scope=KnowledgeScope.GLOBAL.value,
        )
    )
    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="secret",
            content="其他服务器知识",
            domain=KnowledgeDomain.GENERAL.value,
            category="general",
            guild_id=2,
        )
    )

    exact = await service.retrieve("白系", 1)
    assert exact[0].title.startswith("白系"), exact

    alias = await service.retrieve("white song", 1)
    assert alias and alias[0].title.startswith("白系"), alias

    global_result = await service.retrieve("globalterm", 1)
    assert global_result and global_result[0].content == "全局知识"

    hidden = await service.retrieve("secret", 1)
    assert hidden == []


async def test_candidate_approval_and_rejection():
    entry_repo = KnowledgeEntryRepository()
    candidate_repo = KnowledgeCandidateRepository()
    service = KnowledgeService(entry_repo)
    candidate_service = KnowledgeCandidateService(
        candidate_repo,
        service,
        searcher_factory=lambda guild_id: FakeSearcher(),
    )

    candidate = await candidate_service.create_from_topic("候选词", 10, 20)
    assert candidate is not None
    assert candidate.status == CandidateStatus.PENDING.value

    entry = await candidate_service.approve(candidate.candidate_id, 99)
    assert entry is not None
    assert entry.keyword == "候选词"

    reviewed = await candidate_repo.find_by_id(candidate.candidate_id)
    assert reviewed.status == CandidateStatus.APPROVED.value
    assert reviewed.reviewed_by == 99

    snippets = await service.retrieve("候选词", 10)
    assert snippets and snippets[0].content == "候选词 的可靠摘要"

    rejected = await candidate_service.create_from_topic("另一个词", 10, 20)
    assert rejected is not None
    success = await candidate_service.reject(rejected.candidate_id, 99, "bad source")
    assert success is True
    rejected = await candidate_repo.find_by_id(rejected.candidate_id)
    assert rejected.status == CandidateStatus.REJECTED.value
    assert rejected.rejection_reason == "bad source"

    missing = await candidate_service.create_from_topic("missing", 10, 20)
    assert missing is None


def test_risk_assessor_actions():
    assessor = KnowledgeRiskAssessor()
    low = assessor.assess(
        keyword="Arcaea",
        summary="Arcaea 是一款移动端音乐游戏，核心玩法包含立体音符轨道和曲包解锁系统。",
        sources=["https://wikipedia.org/wiki/Arcaea"],
        origin_message="Arcaea 是什么",
    )
    assert low.risk_level == KnowledgeRiskLevel.LOW.value
    assert low.action == KnowledgeAutoAction.APPROVE.value
    assert low.trusted_sources

    medium = assessor.assess(
        keyword="Arcaea",
        summary="Arcaea 是一款移动端音乐游戏，核心玩法包含立体音符轨道和曲包解锁系统。",
        sources=["https://example.test/arcaea"],
        origin_message="Arcaea 是什么",
    )
    assert medium.risk_level == KnowledgeRiskLevel.MEDIUM.value
    assert medium.action == KnowledgeAutoAction.PENDING.value

    no_source = assessor.assess(
        keyword="Arcaea",
        summary="Arcaea 是一款移动端音乐游戏，核心玩法包含立体音符轨道和曲包解锁系统。",
        sources=[],
        origin_message="Arcaea 是什么",
    )
    assert no_source.risk_level == KnowledgeRiskLevel.HIGH.value
    assert no_source.action == KnowledgeAutoAction.DISCARD.value

    private = assessor.assess(
        keyword="小明",
        summary="小明的真实姓名和手机号是私人信息。",
        sources=["https://wikipedia.org/wiki/Example"],
        origin_message="小明手机号是13800138000",
    )
    assert private.risk_level == KnowledgeRiskLevel.HIGH.value
    assert private.action == KnowledgeAutoAction.DISCARD.value
    assert private.privacy_flags

    joke = assessor.assess(
        keyword="哈哈",
        summary="这是聊天中的情绪和玩笑表达，不适合进入知识库。",
        sources=["https://wikipedia.org/wiki/Example"],
        origin_message="哈哈",
    )
    assert joke.risk_level == KnowledgeRiskLevel.HIGH.value
    assert joke.action == KnowledgeAutoAction.DISCARD.value


async def test_auto_learning_risk_actions():
    entry_repo = KnowledgeEntryRepository()
    candidate_repo = KnowledgeCandidateRepository()
    service = KnowledgeService(entry_repo)

    trusted_summary = (
        "Arcaea 是一款移动端音乐游戏，核心玩法包含立体音符轨道、曲包解锁和高难度谱面挑战。"
    )
    candidate_service = KnowledgeCandidateService(
        candidate_repo,
        service,
        searcher_factory=lambda guild_id: FakeSearcher(
            summary=trusted_summary,
            sources=["https://wikipedia.org/wiki/Arcaea"],
        ),
    )

    approved = await candidate_service.create_from_message("Arcaea mobile rhythm game", 10, 20)
    assert approved is not None
    assert approved.status == CandidateStatus.APPROVED.value
    assert approved.risk_level == KnowledgeRiskLevel.LOW.value
    snippets = await service.retrieve("Arcaea", 10)
    assert snippets and snippets[0].source_type == "auto_approved"

    duplicate = await candidate_service.create_from_message("Arcaea mobile rhythm game", 10, 20)
    assert duplicate is None

    medium_repo = KnowledgeCandidateRepository()
    medium_service = KnowledgeCandidateService(
        medium_repo,
        KnowledgeService(KnowledgeEntryRepository()),
        searcher_factory=lambda guild_id: FakeSearcher(
            summary=trusted_summary,
            sources=["https://example.test/arcaea"],
        ),
    )
    pending = await medium_service.create_from_message("Lanota mobile rhythm game", 10, 20)
    assert pending is not None
    assert pending.status == CandidateStatus.PENDING.value
    assert pending.risk_level == KnowledgeRiskLevel.MEDIUM.value
    assert await medium_repo.list_pending(10)

    high_repo = KnowledgeCandidateRepository()
    high_service = KnowledgeCandidateService(
        high_repo,
        KnowledgeService(KnowledgeEntryRepository()),
        searcher_factory=lambda guild_id: FakeSearcher(summary=trusted_summary, sources=[]),
    )
    discarded = await high_service.create_from_message("Phigros mobile rhythm game", 10, 20)
    assert discarded is None
    assert await high_repo.list_by_status(10, None) == []

    private_repo = KnowledgeCandidateRepository()
    private_service = KnowledgeCandidateService(
        private_repo,
        KnowledgeService(KnowledgeEntryRepository()),
        searcher_factory=lambda guild_id: FakeSearcher(
            summary=trusted_summary,
            sources=["https://wikipedia.org/wiki/Example"],
        ),
    )
    private = await private_service.create_from_message("小明手机号是13800138000", 10, 20)
    assert private is None
    assert await private_repo.list_by_status(10, None) == []


async def test_low_risk_can_be_forced_to_pending():
    entry_repo = KnowledgeEntryRepository()
    candidate_repo = KnowledgeCandidateRepository()
    service = KnowledgeService(entry_repo)
    candidate_service = KnowledgeCandidateService(
        candidate_repo,
        service,
        searcher_factory=lambda guild_id: FakeSearcher(
            summary="Arcaea 是一款移动端音乐游戏，核心玩法包含立体音符轨道、曲包解锁和高难度谱面挑战。",
            sources=["https://wikipedia.org/wiki/Arcaea"],
        ),
        risk_assessor=KnowledgeRiskAssessor(auto_approve_low_risk=False),
    )

    candidate = await candidate_service.create_from_message("Arcaea mobile rhythm game", 10, 20)
    assert candidate is not None
    assert candidate.status == CandidateStatus.PENDING.value
    assert candidate.risk_level == KnowledgeRiskLevel.LOW.value
    assert candidate.auto_action == KnowledgeAutoAction.PENDING.value
    assert await service.retrieve("Arcaea", 10) == []


async def test_admin_candidate_visibility_and_permissions():
    cog, entry_repo, candidate_repo, service, _ = build_test_cog()
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="pending1",
            keyword="Lanota",
            summary="Lanota 是一款移动端音乐游戏。",
            guild_id=10,
            requested_by=20,
            sources=["https://example.test/lanota"],
            risk_level=KnowledgeRiskLevel.MEDIUM.value,
            risk_reasons=["needs_review"],
            auto_action=KnowledgeAutoAction.PENDING.value,
        )
    )
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="approved1",
            keyword="Arcaea",
            summary="Arcaea 是一款移动端音乐游戏。",
            guild_id=10,
            requested_by=20,
            sources=["https://wikipedia.org/wiki/Arcaea"],
            status=CandidateStatus.APPROVED.value,
            risk_level=KnowledgeRiskLevel.LOW.value,
            risk_reasons=["trusted_source"],
            trusted_sources=["https://wikipedia.org/wiki/Arcaea"],
            auto_action=KnowledgeAutoAction.APPROVE.value,
        )
    )

    pending_ctx = FakeContext(admin=True)
    await KnowledgeAdminCog.list_candidates.callback(cog, pending_ctx)
    pending_embed = pending_ctx.sent[-1]["embed"]
    assert len(pending_embed.fields) == 1
    assert "pending1" in pending_embed.fields[0].name

    all_ctx = FakeContext(admin=True)
    await KnowledgeAdminCog.list_candidates.callback(cog, all_ctx, "all")
    all_names = "\n".join(field.name for field in all_ctx.sent[-1]["embed"].fields)
    assert "pending1" in all_names and "approved1" in all_names
    assert "risk=" in all_ctx.sent[-1]["embed"].fields[0].value

    detail_ctx = FakeContext(admin=True)
    await KnowledgeAdminCog.show_candidate.callback(cog, detail_ctx, "approved1")
    detail_fields = {field.name: field.value for field in detail_ctx.sent[-1]["embed"].fields}
    assert "风险评估" in detail_fields
    assert "风险原因" in detail_fields
    assert "可信来源命中" in detail_fields

    denied_ctx = FakeContext(admin=False)
    await KnowledgeAdminCog.approve_candidate.callback(cog, denied_ctx, "pending1")
    assert "权限不足" in denied_ctx.sent[-1]["content"]
    assert await service.retrieve("Lanota", 10) == []

    admin_ctx = FakeContext(admin=True)
    await KnowledgeAdminCog.approve_candidate.callback(cog, admin_ctx, "pending1")
    assert admin_ctx.sent[-1]["embed"].title == "候选已批准"
    assert await service.retrieve("Lanota", 10)

    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="auto",
            content="auto approved content",
            guild_id=10,
            source_type="auto_approved",
        )
    )
    stats_ctx = FakeContext(admin=True)
    await KnowledgeAdminCog.knowledge_stats.callback(cog, stats_ctx)
    stats_fields = {field.name: field.value for field in stats_ctx.sent[-1]["embed"].fields}
    assert "健康指标" in stats_fields
    assert "auto-approved entries: 1" in stats_fields["健康指标"]


def test_app_services_bootstrap():
    cfg = Config(token="test", prefix="!", default_lang="en")
    services = build_app_services(cfg, MongoDBManager(uri=""))
    assert services.knowledge_service is not None
    assert services.knowledge_candidate_service is not None
    assert services.lore_service is not None
    assert services.auto_candidate_learning_enabled is False


def test_llm_json_extraction():
    parsed = LLMClient.extract_json('```json\n{"ok": true, "value": 1}\n```')
    assert parsed == {"ok": True, "value": 1}

    try:
        LLMClient.extract_json("not json")
    except Exception:
        pass
    else:
        raise AssertionError("Malformed JSON should raise")


def main():
    asyncio.run(test_retrieval_scope_and_ranking())
    asyncio.run(test_candidate_approval_and_rejection())
    test_risk_assessor_actions()
    asyncio.run(test_auto_learning_risk_actions())
    asyncio.run(test_low_risk_can_be_forced_to_pending())
    asyncio.run(test_admin_candidate_visibility_and_permissions())
    test_app_services_bootstrap()
    test_llm_json_extraction()
    print("Knowledge v2 tests passed")


if __name__ == "__main__":
    main()
