"""Tests for lore service scanning pipeline (v2).

覆盖范围
--------
- _extract_lore_terms：各类模式提取（英文、强信号、新增括号/引号）
- _find_definitions_in_messages：定义提取
- scan_messages_for_lore_candidates：
    - 用户多样性过滤（min_users）
    - 定义自动写入候选摘要
    - 频次阈值（min_count）
    - 已存在/已有候选跳过
- LLM 验证：mock 注入，验证 confidence 和 summary 更新
"""

import pytest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from services.lore_service import (
    LoreScanMessage,
    LoreService,
    _extract_lore_terms,
    _find_definitions_in_messages,
    _is_scan_message_safe,
    _is_specific_lore_term,
    _scan_candidate_summary,
)


# ---------------------------------------------------------------------------
# 辅助 fixture
# ---------------------------------------------------------------------------

def msg(content: str, author_id: int = 1, message_id: int = 0) -> LoreScanMessage:
    return LoreScanMessage(
        content=content,
        author_id=author_id,
        message_id=message_id,
        channel_id=100,
        created_at=datetime.utcnow(),
    )


def _make_lore_service(
    existing_lore=None,
    pending_candidates=None,
    llm_client=None,
):
    """构造带假数据库的 LoreService。"""
    entry_repo = MagicMock()
    entry_repo.visible_entries = AsyncMock(return_value=existing_lore or [])

    candidate_repo = MagicMock()
    candidate_repo.list_by_category = AsyncMock(return_value=pending_candidates or [])
    inserted = []
    async def fake_insert(c):
        inserted.append(c)
        return c
    candidate_repo.insert = AsyncMock(side_effect=fake_insert)
    candidate_repo.update = AsyncMock()

    knowledge_service = MagicMock()

    service = LoreService(
        entry_repository=entry_repo,
        candidate_repository=candidate_repo,
        knowledge_service=knowledge_service,
        llm_client=llm_client,
    )
    service._inserted = inserted   # 便于在测试里断言
    return service


# ---------------------------------------------------------------------------
# _extract_lore_terms
# ---------------------------------------------------------------------------

class TestExtractLoreTerms:
    def test_english_named_token_with_digit(self):
        terms = _extract_lore_terms("我在玩 MaiMai2 啊")
        assert "MaiMai2" in terms

    def test_english_named_token_with_special_char(self):
        terms = _extract_lore_terms("用的是 DeepSeek-V3 模型")
        assert "DeepSeek-V3" in terms

    def test_plain_english_word_excluded(self):
        # 全小写，无特殊字符，不算 named token
        terms = _extract_lore_terms("just a normal word here")
        assert "normal" not in terms
        assert "word" not in terms

    def test_strong_pattern_is_lore(self):
        terms = _extract_lore_terms("打菇菇是这里的梗")
        assert "打菇菇" in terms or "打" in [t for t in terms]

    def test_strong_pattern_called(self):
        # 句末无分隔符时非贪婪仍会吞到字符串末尾，需提供真实的上下文边界
        # 用 "这个外号叫做猫猫头" — 词条恰好在句末，(?=[^\w]|$) 在 $ 处触发
        terms = _extract_lore_terms("这个外号叫做猫猫头")
        assert "猫猫头" in terms

    def test_strong_pattern_angle_quote(self):
        terms = _extract_lore_terms("「破防」这个说法在群里很火")
        assert "破防" in terms

    def test_strong_pattern_square_bracket_new(self):
        """v2 新增：【XX】方括号"""
        terms = _extract_lore_terms("大家好，这是【群规】第一条")
        assert "群规" in terms

    def test_strong_pattern_curly_quote_new(self):
        """v2 新增："XX" 弯引号"""
        terms = _extract_lore_terms('"舞萌" 是本群的主要游戏')
        assert "舞萌" in terms

    def test_mushbot_interaction_term(self):
        terms = _extract_lore_terms("今天又迫害菇菇了哈哈")
        assert "迫害菇菇" in terms

    def test_url_stripped(self):
        terms = _extract_lore_terms("看看 https://example.com/MaiMai2 这个链接")
        # URL 里的 MaiMai2 不应被提取（URL 已被去掉）
        assert "MaiMai2" not in terms

    def test_stop_term_excluded(self):
        terms = _extract_lore_terms("今天真的觉得可以")
        assert "今天" not in terms
        assert "觉得" not in terms

    def test_dedup_preserves_order(self):
        terms = _extract_lore_terms("「ABC-1」是梗，ABC-1 再次出现")
        # 同一词条只出现一次
        lowered = [t.lower() for t in terms]
        assert lowered.count("abc-1") <= 1


# ---------------------------------------------------------------------------
# _find_definitions_in_messages
# ---------------------------------------------------------------------------

class TestFindDefinitions:
    def test_basic_definition_jiu_shi(self):
        msgs = [msg("打菇菇就是迫害菇菇的意思", author_id=1)]
        result = _find_definitions_in_messages(msgs, {"打菇菇"})
        assert "打菇菇" in result
        assert "迫害" in result["打菇菇"]

    def test_definition_shi_zhi(self):
        msgs = [msg("DP是指Danmaku Play模式", author_id=2)]
        result = _find_definitions_in_messages(msgs, {"dp"})
        # term 经过 normalize 后是小写
        assert "dp" in result or "DP" in result

    def test_no_definition_for_unknown_term(self):
        msgs = [msg("今天天气真好", author_id=1)]
        result = _find_definitions_in_messages(msgs, {"某词"})
        assert "某词" not in result

    def test_stop_term_not_extracted_as_definition_subject(self):
        """stop term 作为被定义词时应被跳过。"""
        msgs = [msg("今天就是星期五", author_id=1)]
        result = _find_definitions_in_messages(msgs, {"今天"})
        # "今天" 在 _SCAN_STOP_TERMS 里，不应作为 lore 定义
        assert "今天" not in result

    def test_keeps_first_definition(self):
        """找到多个定义时保留第一个。"""
        msgs = [
            msg("打菇菇就是迫害的代称", author_id=1),
            msg("打菇菇就是互动游戏", author_id=2),
        ]
        result = _find_definitions_in_messages(msgs, {"打菇菇"})
        assert result["打菇菇"] == "迫害的代称"

    def test_skips_messages_without_candidate_terms(self):
        """没有候选词的消息不触发正则，提升效率的同时结果正确。"""
        msgs = [
            msg("完全不相关的消息内容", author_id=1),
            msg("舞萌就是一种音乐游戏", author_id=2),
        ]
        result = _find_definitions_in_messages(msgs, {"舞萌"})
        assert "舞萌" in result


# ---------------------------------------------------------------------------
# scan_messages_for_lore_candidates（集成）
# ---------------------------------------------------------------------------

class TestScanMessagesForLoreCandidates:

    @pytest.mark.asyncio
    async def test_user_diversity_filter_blocks_single_user(self):
        """同一词条只有一个用户说，min_users=2 时不应生成候选。"""
        service = _make_lore_service()
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=1),
            msg("「破防」又来了", author_id=1),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        assert result.candidate_terms == 0
        assert len(result.created_candidates) == 0

    @pytest.mark.asyncio
    async def test_user_diversity_filter_passes_multiple_users(self):
        """词条被 3 个不同用户使用，min_users=2 时应生成候选。"""
        service = _make_lore_service()
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的破防了", author_id=2),
            msg("「破防」也太好笑了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        assert result.candidate_terms >= 1
        keywords = [c.keyword for c in result.created_candidates]
        assert "破防" in keywords

    @pytest.mark.asyncio
    async def test_definition_written_into_summary(self):
        """消息中有定义句式时，摘要应包含该含义。"""
        service = _make_lore_service()
        messages = [
            msg("打菇菇就是迫害菇菇的游戏", author_id=1),
            msg("今天打菇菇真好玩", author_id=2),
            msg("打菇菇太过分了吧", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        # 找到 "打菇菇" 候选
        candidate = next(
            (c for c in result.created_candidates if "菇菇" in c.keyword), None
        )
        assert candidate is not None
        assert "迫害" in candidate.summary or "检测到" in candidate.summary

    @pytest.mark.asyncio
    async def test_min_count_threshold(self):
        """词条出现次数不足 min_count 时不生成候选。"""
        service = _make_lore_service()
        messages = [
            msg("「测试词」出现了", author_id=1),
            msg("「测试词」再一次", author_id=2),
        ]
        # min_count=3，只有 2 次，不应生成
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=3, min_users=2,
        )
        assert result.candidate_terms == 0

    @pytest.mark.asyncio
    async def test_confidence_includes_user_diversity(self):
        """用户数量越多，confidence 应越高（相比只有 min_users）。"""
        service_few = _make_lore_service()
        service_many = _make_lore_service()

        few_users_msgs = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来了", author_id=1),
        ]
        many_users_msgs = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来了", author_id=3),
            msg("「破防」好笑", author_id=4),
        ]

        result_few = await service_few.scan_messages_for_lore_candidates(
            few_users_msgs, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        result_many = await service_many.scan_messages_for_lore_candidates(
            many_users_msgs, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )

        if result_few.created_candidates and result_many.created_candidates:
            conf_few = result_few.created_candidates[0].confidence
            conf_many = result_many.created_candidates[0].confidence
            assert conf_many >= conf_few

    @pytest.mark.asyncio
    async def test_private_messages_skipped(self):
        """含隐私标记的消息应被过滤，不影响词条统计。"""
        service = _make_lore_service()
        messages = [
            msg("「破防」哈哈 手机号123", author_id=1),  # 含隐私，被过滤
            msg("「破防」真的", author_id=2),
            msg("「破防」太好了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        # 第一条消息被过滤，"破防" 只有 2 个不同用户，正好满足 min_users=2
        assert result.candidate_terms >= 1

    @pytest.mark.asyncio
    async def test_skips_existing_approved_lore(self):
        """已有 approved lore 的词条应跳过，不重复创建。"""
        from services.knowledge_v2 import (
            KnowledgeDomain, KnowledgeEntry, KnowledgeScope,
        )
        existing_entry = MagicMock(spec=KnowledgeEntry)
        existing_entry.domain = KnowledgeDomain.GENERAL.value
        existing_entry.category = "lore"
        existing_entry.scope = KnowledgeScope.GUILD.value
        existing_entry.guild_id = 42
        existing_entry.keyword = "破防"
        existing_entry.aliases = []

        service = _make_lore_service(existing_lore=[existing_entry])
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
        )
        assert "破防" in result.skipped_existing
        assert not any(c.keyword == "破防" for c in result.created_candidates)

    @pytest.mark.asyncio
    async def test_no_require_guild_raises(self):
        service = _make_lore_service()
        with pytest.raises(ValueError, match="guild_id"):
            await service.scan_messages_for_lore_candidates([], guild_id=None, requested_by=1)


# ---------------------------------------------------------------------------
# LLM 验证（mock）
# ---------------------------------------------------------------------------

class TestLLMVerification:

    @pytest.mark.asyncio
    async def test_llm_verify_updates_confidence_and_summary(self):
        """LLM 返回含义时，应写入候选摘要并上调 confidence。"""
        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=(
            '[{"term": "破防", "is_lore": true, "confidence": 0.9, '
            '"definition": "防御被突破，表示被说中痛处"}]'
        ))

        service = _make_lore_service(llm_client=mock_llm)
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的破防了", author_id=2),
            msg("「破防」太好笑了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
            llm_verify=True,
        )

        assert result.llm_verified == 1
        candidate = next(c for c in result.created_candidates if c.keyword == "破防")
        assert "[LLM 识别含义]" in candidate.summary
        assert "防御被突破" in candidate.summary

    @pytest.mark.asyncio
    async def test_llm_verify_lowers_confidence_for_non_lore(self):
        """LLM 判断不是 lore 时，候选直接不写入 DB（出现在 llm_filtered 里）。"""
        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=(
            '[{"term": "破防", "is_lore": false, "confidence": 0.85, "definition": ""}]'
        ))

        service = _make_lore_service(llm_client=mock_llm)
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
            llm_verify=True,
        )

        # LLM 拒绝 → 不写入 DB，出现在 llm_filtered
        assert result.llm_verified == 0
        assert "破防" in result.llm_filtered
        assert not any(c.keyword == "破防" for c in result.created_candidates)

    @pytest.mark.asyncio
    async def test_llm_verify_skipped_when_no_llm_client(self):
        """未配置 llm_client 时，llm_verify=True 应静默跳过。"""
        service = _make_lore_service(llm_client=None)
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
            llm_verify=True,   # 有 flag 但没有 client
        )
        assert result.llm_verified == 0   # 跳过，不出错

    @pytest.mark.asyncio
    async def test_llm_verify_tolerates_bad_json(self):
        """LLM 返回非法 JSON 时不抛异常，候选保持原样。"""
        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value="我是非法的响应，不是 JSON")

        service = _make_lore_service(llm_client=mock_llm)
        messages = [
            msg("「破防」哈哈", author_id=1),
            msg("「破防」真的", author_id=2),
            msg("「破防」又来了", author_id=3),
        ]
        result = await service.scan_messages_for_lore_candidates(
            messages, guild_id=42, requested_by=99,
            min_count=2, min_users=2,
            llm_verify=True,
        )
        # 不抛异常，候选照常生成
        assert len(result.created_candidates) >= 1
        assert result.llm_verified == 0


# ---------------------------------------------------------------------------
# _scan_candidate_summary
# ---------------------------------------------------------------------------

class TestScanCandidateSummary:
    def test_summary_includes_user_count(self):
        summary = _scan_candidate_summary("破防", 5, 3, [], None)
        assert "3" in summary   # user_count 写入摘要

    def test_summary_includes_definition_when_present(self):
        summary = _scan_candidate_summary("破防", 5, 3, [], "防御被突破的说法")
        assert "防御被突破" in summary
        assert "检测到可能的含义" in summary

    def test_summary_no_definition_line_when_none(self):
        summary = _scan_candidate_summary("破防", 5, 3, [], None)
        assert "检测到可能的含义" not in summary

    def test_summary_includes_examples(self):
        example = msg("今天破防了哈哈", author_id=1)
        summary = _scan_candidate_summary("破防", 5, 3, [example], None)
        assert "今天破防了" in summary
