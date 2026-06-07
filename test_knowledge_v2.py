"""Unit tests for Knowledge v2 services."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from chat.knowledge.knowledge_searcher import Knowledge
from services.knowledge_v2 import (
    CandidateStatus,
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
    test_llm_json_extraction()
    print("Knowledge v2 tests passed")


if __name__ == "__main__":
    main()
