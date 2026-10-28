"""Tests for guild lore built on Knowledge v2."""

import asyncio
from datetime import datetime
import importlib.util
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import AgentContextAssembler, AgentInput
from chat.context.context_builder import BotState, ContextBuilder
from config import Config
from services.knowledge_v2 import (
    CandidateStatus,
    KnowledgeCandidate,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgeEntryRepository,
    KnowledgeScope,
    KnowledgeService,
    KnowledgeCandidateRepository,
)
from services.lore_service import (
    APPROVED_LORE_SOURCE,
    LORE_CATEGORY,
    LoreScanMessage,
    MANUAL_LORE_SOURCE,
    LoreService,
)

lore_path = os.path.join(ROOT, "src", "cogs", "lore.py")
lore_spec = importlib.util.spec_from_file_location("lore_test_module", lore_path)
lore_module = importlib.util.module_from_spec(lore_spec)
assert lore_spec and lore_spec.loader
lore_spec.loader.exec_module(lore_module)
LoreCog = lore_module.LoreCog


class FakeCtx:
    def __init__(self, *, admin=True, guild_id=10, channel=None, channels=None):
        me = SimpleNamespace(id=999)
        self.channel = channel or SimpleNamespace(id=20)
        text_channels = channels if channels is not None else ([self.channel] if channel else [])
        self.guild = (
            SimpleNamespace(id=guild_id, name="Guild", me=me, text_channels=text_channels)
            if guild_id is not None
            else None
        )
        self.message = SimpleNamespace(id=30)
        self.author = SimpleNamespace(
            id=99 if admin else 123,
            guild_permissions=SimpleNamespace(administrator=admin),
        )
        self.sent = []

    async def send(self, content=None, *, embed=None, file=None):
        self.sent.append({"content": content, "embed": embed, "file": file})

    def typing(self):
        return FakeTyping()


class FakeTyping:
    async def __aenter__(self):
        return None

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeChannel:
    def __init__(self, messages, channel_id=20):
        self.id = channel_id
        self.messages = messages

    def permissions_for(self, member):
        return SimpleNamespace(read_message_history=True, view_channel=True)

    async def history(self, **kwargs):
        for message in self.messages:
            yield message


class FakeDiscordMessage:
    def __init__(self, content, message_id, *, channel_id=20, bot=False):
        self.content = content
        self.id = message_id
        self.channel = SimpleNamespace(id=channel_id)
        self.author = SimpleNamespace(id=message_id + 100, bot=bot)
        self.created_at = datetime.now()


def build_lore_stack():
    entry_repo = KnowledgeEntryRepository()
    candidate_repo = KnowledgeCandidateRepository()
    knowledge_service = KnowledgeService(entry_repo)
    lore_service = LoreService(
        entry_repository=entry_repo,
        candidate_repository=candidate_repo,
        knowledge_service=knowledge_service,
    )
    return entry_repo, candidate_repo, knowledge_service, lore_service


def build_cog(lore_service, knowledge_service, candidate_repo):
    cfg = Config(token="test", prefix="!", default_lang="en")
    candidate_service = lore_module.KnowledgeCandidateService(candidate_repo, knowledge_service)
    services = SimpleNamespace(
        lore_service=lore_service,
        knowledge_service=knowledge_service,
        knowledge_candidates=candidate_repo,
        knowledge_candidate_service=candidate_service,
    )
    return LoreCog(bot=None, cfg=cfg, services=services)


async def test_lore_service_add_suggest_duplicate_delete():
    entry_repo, candidate_repo, knowledge_service, lore_service = build_lore_stack()

    entry = await lore_service.add_lore(
        "吃菇菇",
        "在本群这是调侃 mushBot 的玩笑，不是字面吃东西。",
        10,
        99,
        aliases=["吃mushbot", "吃机器人"],
    )
    assert entry.domain == KnowledgeDomain.GENERAL.value
    assert entry.category == LORE_CATEGORY
    assert entry.scope == KnowledgeScope.GUILD.value
    assert entry.guild_id == 10
    assert entry.source_type == MANUAL_LORE_SOURCE

    duplicate = await lore_service.add_lore("吃mushbot", "重复解释", 10, 99)
    assert duplicate.entry_id == entry.entry_id
    assert len(await lore_service.search_lore("吃菇菇", 10)) == 1

    approved_conflict = await lore_service.suggest_lore(
        "吃机器人",
        "重复候选",
        10,
        123,
    )
    assert approved_conflict is None

    candidate = await lore_service.suggest_lore("猫盘", "本群对某个盘子的自定义称呼。", 10, 123)
    assert candidate is not None
    assert candidate.status == CandidateStatus.PENDING.value
    assert candidate.proposed_domain == KnowledgeDomain.GENERAL.value
    assert candidate.proposed_category == LORE_CATEGORY
    assert candidate.risk_reasons == ["guild_lore_needs_admin_review"]
    assert await knowledge_service.retrieve("猫盘", 10) == []

    duplicate_candidate = await lore_service.suggest_lore("猫盘", "重复 pending", 10, 123)
    assert duplicate_candidate.candidate_id == candidate.candidate_id

    other_guild_delete = await lore_service.delete_lore("吃菇菇", 11)
    assert other_guild_delete is False
    assert await lore_service.search_lore("吃菇菇", 10)

    deleted = await lore_service.delete_lore("吃菇菇", 10)
    assert deleted is True
    assert await lore_service.search_lore("吃菇菇", 10) == []

    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="global lore should not leak",
            content="global",
            domain=KnowledgeDomain.GENERAL.value,
            category=LORE_CATEGORY,
            scope=KnowledgeScope.GLOBAL.value,
        )
    )
    assert await lore_service.search_lore("global lore", 10) == []


async def test_lore_retrieval_priority_and_scope():
    entry_repo, candidate_repo, service, lore_service = build_lore_stack()
    await lore_service.add_lore(
        "吃菇菇",
        "在本群这是调侃 mushBot 的玩笑。",
        10,
        99,
        aliases=["吃mushbot"],
    )
    await lore_service.add_lore("猫盘", "本群自定义称呼。", 11, 99)
    await entry_repo.upsert(
        KnowledgeEntry(
            keyword="菇菇",
            content="普通 general knowledge 提到吃菇菇。",
            domain=KnowledgeDomain.GENERAL.value,
            category="general",
            guild_id=10,
        )
    )
    await candidate_repo.insert(
        KnowledgeCandidate(
            keyword="待定梗",
            summary="pending 不应该参与回复。",
            guild_id=10,
            requested_by=123,
            proposed_domain=KnowledgeDomain.GENERAL.value,
            proposed_category=LORE_CATEGORY,
        )
    )

    exact = await service.retrieve("吃菇菇", 10)
    assert exact and exact[0].category == LORE_CATEGORY
    assert exact[0].content == "在本群这是调侃 mushBot 的玩笑。"
    assert exact[0].format_for_prompt().startswith("[本群lore]")

    alias = await service.retrieve("吃mushbot", 10)
    assert alias and alias[0].category == LORE_CATEGORY

    hidden = await service.retrieve("猫盘", 10)
    assert hidden == []

    pending = await service.retrieve("待定梗", 10)
    assert pending == []


async def test_lore_scan_service_creates_pending_candidates():
    _, _, knowledge_service, lore_service = build_lore_stack()
    # 给每条消息分配不同 author_id，满足 min_users=2 用户多样性过滤
    messages = [
        LoreScanMessage("今天又吃了菇菇，味道不错", author_id=1, message_id=1, channel_id=20),
        LoreScanMessage("吃菇菇这个梗也太怪了", author_id=2, message_id=2, channel_id=20),
        LoreScanMessage("我看你们又在吃了菇菇", author_id=3, message_id=3, channel_id=20),
        LoreScanMessage("小明手机号是13800138000，吃菇菇", author_id=1, message_id=4, channel_id=20),
    ]

    result = await lore_service.scan_messages_for_lore_candidates(
        messages,
        10,
        99,
        min_count=3,
        max_candidates=5,
    )
    keywords = {candidate.keyword for candidate in result.created_candidates}
    assert "吃菇菇" in keywords
    candidate = next(item for item in result.created_candidates if item.keyword == "吃菇菇")
    assert candidate.status == CandidateStatus.PENDING.value
    assert "guild_lore_scan_candidate" in candidate.risk_reasons
    assert "管理员批准前请确认真实含义" in candidate.summary
    assert candidate.sources
    assert await knowledge_service.retrieve("吃菇菇", 10) == []

    duplicate = await lore_service.scan_messages_for_lore_candidates(messages, 10, 99, min_count=3)
    assert "吃菇菇" in duplicate.skipped_pending


async def test_lore_scan_rejects_common_chat_fragments():
    _, _, _, lore_service = build_lore_stack()
    messages = [
        LoreScanMessage("你觉得这玩意能吃吗", message_id=1, channel_id=20),
        LoreScanMessage("菇菇你看看我今天吃了这个，你觉得怎么样", message_id=2, channel_id=20),
        LoreScanMessage("就这个啊，你觉得这个怎么样", message_id=3, channel_id=20),
        LoreScanMessage("我今天吃了这个，你觉得怎么样", message_id=4, channel_id=20),
        LoreScanMessage("今天吃这个感觉还行", message_id=5, channel_id=20),
    ]

    result = await lore_service.scan_messages_for_lore_candidates(
        messages,
        10,
        99,
        min_count=3,
        max_candidates=5,
    )
    assert result.created_candidates == []
    assert result.candidate_terms == 0


async def test_clear_pending_lore_candidates_only():
    _, candidate_repo, _, lore_service = build_lore_stack()
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="pending-lore",
            keyword="吃菇菇",
            summary="pending lore",
            guild_id=10,
            requested_by=1,
            proposed_domain=KnowledgeDomain.GENERAL.value,
            proposed_category=LORE_CATEGORY,
            status=CandidateStatus.PENDING.value,
        )
    )
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="rejected-lore",
            keyword="旧梗",
            summary="rejected lore",
            guild_id=10,
            requested_by=1,
            proposed_domain=KnowledgeDomain.GENERAL.value,
            proposed_category=LORE_CATEGORY,
            status=CandidateStatus.REJECTED.value,
        )
    )
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="pending-game",
            keyword="Arcaea",
            summary="pending game",
            guild_id=10,
            requested_by=1,
            proposed_domain=KnowledgeDomain.GAME.value,
            proposed_category="arcaea",
            status=CandidateStatus.PENDING.value,
        )
    )

    deleted = await lore_service.clear_pending_lore_candidates(10)
    assert deleted == 1
    assert await candidate_repo.find_by_id("pending-lore") is None
    assert await candidate_repo.find_by_id("rejected-lore") is not None
    assert await candidate_repo.find_by_id("pending-game") is not None


async def test_lore_commands_permissions_and_review_flow():
    _, candidate_repo, knowledge_service, lore_service = build_lore_stack()
    cog = build_cog(lore_service, knowledge_service, candidate_repo)

    help_ctx = FakeCtx(admin=True)
    await LoreCog.lore_help.callback(cog, help_ctx)
    help_fields = {field.name: field.value for field in help_ctx.sent[-1]["embed"].fields}
    assert "!lore_scan [days=7] [per_channel_limit=1000]" in help_fields["管理员"]
    assert "!lore_clear_candidates CONFIRM" in help_fields["管理员"]
    assert "!lore_approve <candidate_id> [| 正式解释]" in help_fields["管理员"]

    user = FakeCtx(admin=False)
    await LoreCog.lore_suggest.callback(
        cog,
        user,
        payload="吃菇菇 | 这是调侃 mushBot 的玩笑。",
    )
    assert "已提交 lore 候选" in user.sent[-1]["content"]

    denied = FakeCtx(admin=False)
    await LoreCog.lore_add.callback(cog, denied, payload="猫盘 | 本群称呼。")
    assert "权限不足" in denied.sent[-1]["content"]

    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="notlore1",
            keyword="Arcaea",
            summary="不是 lore",
            guild_id=10,
            requested_by=1,
            proposed_domain=KnowledgeDomain.GAME.value,
            proposed_category="arcaea",
        )
    )

    admin_list = FakeCtx(admin=True)
    await LoreCog.lore_candidates.callback(cog, admin_list)
    embed = admin_list.sent[-1]["embed"]
    assert embed.title == "待审核 lore"
    assert len(embed.fields) == 1
    candidate_id = embed.fields[0].name.split(" · ")[0]

    admin_approve = FakeCtx(admin=True)
    await LoreCog.lore_approve.callback(
        cog,
        admin_approve,
        candidate_id,
        content="| 在本群这是调侃 mushBot 的玩笑，不是字面吃东西。",
    )
    approved_embed = admin_approve.sent[-1]["embed"]
    assert approved_embed.title == "Lore 候选已批准"

    snippets = await knowledge_service.retrieve("吃菇菇", 10)
    assert snippets and snippets[0].source_type == APPROVED_LORE_SOURCE
    assert snippets[0].content == "在本群这是调侃 mushBot 的玩笑，不是字面吃东西。"

    query_ctx = FakeCtx(admin=False)
    await LoreCog.lore.callback(cog, query_ctx, keyword="吃菇菇")
    assert query_ctx.sent[-1]["embed"].title == "本群 lore：吃菇菇"

    reject_non_lore = FakeCtx(admin=True)
    await LoreCog.lore_reject.callback(cog, reject_non_lore, "notlore1", reason="not lore")
    assert "不是 lore" in reject_non_lore.sent[-1]["content"]


async def test_lore_admin_alias_delete_and_runtime_context():
    _, candidate_repo, knowledge_service, lore_service = build_lore_stack()
    cog = build_cog(lore_service, knowledge_service, candidate_repo)

    admin = FakeCtx(admin=True)
    await LoreCog.lore_add.callback(
        cog,
        admin,
        payload="吃菇菇 | 在本群这是调侃 mushBot 的玩笑。",
    )
    assert admin.sent[-1]["embed"].title == "Lore 已添加"

    alias_ctx = FakeCtx(admin=True)
    await LoreCog.lore_alias.callback(cog, alias_ctx, payload="吃菇菇 | 吃mushbot,吃机器人")
    alias_fields = {field.name: field.value for field in alias_ctx.sent[-1]["embed"].fields}
    assert "吃mushbot" in alias_fields["别名"]

    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        knowledge_service=knowledge_service,
    )
    msg_obj = SimpleNamespace(author=SimpleNamespace(display_name="Alice"), reference=None)
    context = await assembler.build(
        AgentInput(
            guild_id=10,
            channel_id=20,
            user_id=30,
            bot_user_id=999,
            content="我今天吃了菇菇",
            guild_name="Guild",
            channel_name="general",
            is_mentioned=True,
            trigger_type="mention",
            message_length=7,
        ),
        [(datetime.now().timestamp(), 30, "我今天吃了菇菇", False, False, msg_obj)],
        BotState(),
    )
    assert context.memory_snippets == []
    assert context.knowledge_snippets
    assert context.knowledge_snippets[0].startswith("[本群lore]")

    delete_ctx = FakeCtx(admin=True)
    await LoreCog.lore_delete.callback(cog, delete_ctx, keyword="吃菇菇")
    assert "已删除" in delete_ctx.sent[-1]["content"]


async def test_lore_clear_candidates_command_requires_confirm():
    _, candidate_repo, knowledge_service, lore_service = build_lore_stack()
    cog = build_cog(lore_service, knowledge_service, candidate_repo)
    await candidate_repo.insert(
        KnowledgeCandidate(
            candidate_id="pending-lore",
            keyword="吃菇菇",
            summary="pending lore",
            guild_id=10,
            requested_by=1,
            proposed_domain=KnowledgeDomain.GENERAL.value,
            proposed_category=LORE_CATEGORY,
            status=CandidateStatus.PENDING.value,
        )
    )

    no_confirm = FakeCtx(admin=True)
    await LoreCog.lore_clear_candidates.callback(cog, no_confirm)
    assert "CONFIRM" in no_confirm.sent[-1]["content"]
    assert await candidate_repo.find_by_id("pending-lore") is not None

    denied = FakeCtx(admin=False)
    await LoreCog.lore_clear_candidates.callback(cog, denied, "CONFIRM")
    assert "权限不足" in denied.sent[-1]["content"]
    assert await candidate_repo.find_by_id("pending-lore") is not None

    confirmed = FakeCtx(admin=True)
    await LoreCog.lore_clear_candidates.callback(cog, confirmed, "CONFIRM")
    assert "已清空 pending lore candidates：1 条" == confirmed.sent[-1]["content"]
    assert await candidate_repo.find_by_id("pending-lore") is None


async def test_lore_scan_command_scans_channel_history():
    _, candidate_repo, knowledge_service, lore_service = build_lore_stack()
    cog = build_cog(lore_service, knowledge_service, candidate_repo)
    channel_one = FakeChannel(
        [
            FakeDiscordMessage("今天又吃了菇菇，味道不错", 1, channel_id=20),
            FakeDiscordMessage("吃菇菇这个梗也太怪了", 2, channel_id=20),
            FakeDiscordMessage("!lore_add 不应该被扫描", 4),
            FakeDiscordMessage("机器人消息吃菇菇", 5, bot=True),
        ],
        channel_id=20,
    )
    channel_two = FakeChannel(
        [
            FakeDiscordMessage("我看你们又在吃了菇菇", 6, channel_id=21),
        ],
        channel_id=21,
    )
    ctx = FakeCtx(admin=True, channel=channel_one, channels=[channel_one, channel_two])
    await LoreCog.lore_scan.callback(cog, ctx)

    embed = ctx.sent[-1]["embed"]
    assert embed.title == "Lore 扫描完成"
    stats = {field.name: field.value for field in embed.fields}
    assert "扫描频道: 2" in stats["扫描统计"]
    names = "\n".join(field.name for field in embed.fields)
    assert "吃菇菇" in names
    pending = await lore_service.list_lore_candidates(10)
    assert any(candidate.keyword == "吃菇菇" for candidate in pending)


def main():
    asyncio.run(test_lore_service_add_suggest_duplicate_delete())
    asyncio.run(test_lore_retrieval_priority_and_scope())
    asyncio.run(test_lore_scan_service_creates_pending_candidates())
    asyncio.run(test_lore_scan_rejects_common_chat_fragments())
    asyncio.run(test_clear_pending_lore_candidates_only())
    asyncio.run(test_lore_commands_permissions_and_review_flow())
    asyncio.run(test_lore_admin_alias_delete_and_runtime_context())
    asyncio.run(test_lore_clear_candidates_command_requires_confirm())
    asyncio.run(test_lore_scan_command_scans_channel_history())
    print("Lore tests passed")


if __name__ == "__main__":
    main()
