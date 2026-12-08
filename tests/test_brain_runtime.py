"""Tests for the Phase 2 live tool-calling loop (BrainRuntime).

全部用假 LLMClient，不触网。验证：终止工具收尾、search 多轮喂回、副作用执行、
reply 去 emoji、纯文本兜底、轮数上限。
"""

import sys
from types import SimpleNamespace

sys.path.insert(0, "src")

from chat.agent.brain_runtime import (
    BrainRuntime,
    MENTION_STREAK_HINT_THRESHOLD,
    strip_emoji,
)
from services.llm_client import ToolCall, ToolChatResponse


# ---------------------------------------------------------------------------
# 测试替身
# ---------------------------------------------------------------------------

def _resp(*calls, content=""):
    """构造一个 ToolChatResponse。calls 是 (name, args) 元组列表。"""
    tool_calls = [
        ToolCall(id=f"call_{i}", name=name, arguments=args, raw_arguments="")
        for i, (name, args) in enumerate(calls)
    ]
    return ToolChatResponse(
        content=content,
        tool_calls=tool_calls,
        message={"role": "assistant", "content": content, "tool_calls": []},
    )


class FakeLLM:
    def __init__(self, responses, chat_reply=None, chat_error=None):
        self.responses = list(responses)
        self.message_history = []  # 每次调用时收到的 messages 快照
        # 二段式/卖萌词轻量自检（_check_and_fix_tone）用的 chat()：
        # chat_reply 固定返回值；chat_error 设了就抛异常，验证 fail-open。
        self.chat_reply = chat_reply
        self.chat_error = chat_error
        self.chat_calls = []  # 每次 chat() 收到的 messages 快照

    async def chat_with_tools(self, messages, **kwargs):
        self.message_history.append(list(messages))
        return self.responses.pop(0)

    async def chat(self, messages, **kwargs):
        self.chat_calls.append(list(messages))
        if self.chat_error is not None:
            raise self.chat_error
        if self.chat_reply is not None:
            return self.chat_reply
        # 默认原样回显草稿（模拟"没命中违规"），不影响不关心 tone check 的既有测试。
        user_content = messages[-1]["content"]
        marker = "草稿回复: "
        idx = user_content.find(marker)
        return user_content[idx + len(marker):] if idx != -1 else user_content


class FakeSearch:
    def __init__(self, summary="搜索结果：2加2等于4", ok=True):
        self.queries = []
        self._summary = summary
        self._ok = ok

    async def search_for_reply(self, query, guild_id):
        self.queries.append((query, guild_id))
        return SimpleNamespace(ok=self._ok, format_for_prompt=lambda: self._summary)


class FakeSink:
    def __init__(self):
        self.scheduled = []
        self.remembered = []

    async def schedule_followup(self, args, ctx):
        self.scheduled.append(args)
        return "已排回访"

    async def remember(self, args, ctx):
        self.remembered.append(args)
        return "记下了"


def _input(content="hi", is_mentioned=False, guild_id=1, mention_streak=0):
    return SimpleNamespace(
        content=content,
        is_mentioned=is_mentioned,
        guild_id=guild_id,
        mention_streak=mention_streak,
    )


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

async def test_reply_terminal_strips_emoji():
    llm = FakeLLM([_resp(("reply", {"text": "好的🍄喵"}))])
    rt = BrainRuntime(llm)
    out = await rt.run(_input(), None)
    assert out.kind == "reply"
    assert out.reply_text == "好的喵"  # emoji 去掉，中文保留
    assert out.should_send is True
    assert out.rounds == 1


async def test_tone_check_rewrites_two_part_structure():
    # 草稿是"复述+反应"的二段式；tone-check 命中后改写成只保留反应那半句。
    llm = FakeLLM(
        [_resp(("reply", {"text": "玩偶都出国旅游了，我还在这躺着"}))],
        chat_reply="我还在这躺着",
    )
    out = await BrainRuntime(llm).run(_input(content="看我家玩偶出国旅游的照片"), None)
    assert out.kind == "reply"
    assert out.reply_text == "我还在这躺着"
    assert len(llm.chat_calls) == 1


async def test_tone_check_fails_open_on_error():
    # tone-check 调用本身失败（超时/网络错）要 fail-open：原样发草稿，不能让自检
    # 的不可用拖垮主回复链路。
    llm = FakeLLM(
        [_resp(("reply", {"text": "还挺可爱的"}))],
        chat_error=RuntimeError("timeout"),
    )
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "reply"
    assert out.reply_text == "还挺可爱的"


async def test_tone_check_empty_result_downgrades_to_no_reply():
    # tone-check 判断"改写后啥都不剩"（比如整句就是口头禅本身）时，应该直接沉默，
    # 而不是发一句空话。
    llm = FakeLLM(
        [_resp(("reply", {"text": "喵"}))],
        chat_reply="",
    )
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "no_reply"
    assert out.reply_text == ""
    assert out.should_send is False


async def test_react_terminal_keeps_emoji():
    llm = FakeLLM([_resp(("react", {"emoji": "👍"}))])
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "react"
    assert out.reaction == "👍"
    assert out.should_send is True


async def test_stay_silent_is_no_reply():
    llm = FakeLLM([_resp(("stay_silent", {"reason": "闲聊"}))])
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "no_reply"
    assert out.should_send is False


async def test_search_then_reply_two_rounds():
    llm = FakeLLM([
        _resp(("search", {"query": "1+1"})),
        _resp(("reply", {"text": "等于2"})),
    ])
    search = FakeSearch()
    out = await BrainRuntime(llm, search_tool=search).run(
        _input(content="1+1等于几", is_mentioned=True), None, search_allowed=True
    )
    assert out.kind == "reply"
    assert out.reply_text == "等于2"
    assert out.rounds == 2
    assert search.queries == [("1+1", 1)]
    # 第二轮请求里应包含上一轮的 assistant + tool 结果消息
    assert any(m.get("role") == "tool" for m in llm.message_history[1])


async def test_schedule_followup_plus_reply_combo():
    llm = FakeLLM([
        _resp(
            ("schedule_followup", {"note": "问poster", "delay_bucket": "tomorrow"}),
            ("reply", {"text": "加油"}),
        )
    ])
    sink = FakeSink()
    out = await BrainRuntime(llm, sink=sink).run(_input(), None)
    assert out.kind == "reply"
    assert out.reply_text == "加油"
    assert len(sink.scheduled) == 1
    assert len(out.side_effects) == 1
    assert out.side_effects[0].type == "schedule_followup"
    assert out.side_effects[0].ok is True


async def test_side_effect_only_stays_silent():
    llm = FakeLLM([_resp(("remember", {"kind": "lore", "summary": "脱壳机自己加了壳"}))])
    sink = FakeSink()
    out = await BrainRuntime(llm, sink=sink).run(_input(), None)
    assert out.kind == "no_reply"
    assert len(sink.remembered) == 1
    assert out.side_effects[0].type == "remember"


async def test_plain_text_without_tool_calls_becomes_reply():
    llm = FakeLLM([_resp(content="顺嘴说一句")])
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "reply"
    assert out.reply_text == "顺嘴说一句"


async def test_empty_reply_text_is_no_reply():
    llm = FakeLLM([_resp(("reply", {"text": "🍄"}))])  # 全是 emoji，去掉后为空
    out = await BrainRuntime(llm).run(_input(), None)
    assert out.kind == "no_reply"


async def test_max_rounds_caps_search_loop():
    llm = FakeLLM([_resp(("search", {"query": "q"})) for _ in range(3)])
    search = FakeSearch()
    out = await BrainRuntime(llm, search_tool=search, max_rounds=3).run(
        _input(), None, search_allowed=True
    )
    assert out.kind == "no_reply"
    assert out.rounds == 3
    assert len(search.queries) == 3


async def test_search_blocked_when_not_allowed():
    llm = FakeLLM([
        _resp(("search", {"query": "q"})),
        _resp(("stay_silent", {"reason": "查不了"})),
    ])
    search = FakeSearch()
    out = await BrainRuntime(llm, search_tool=search).run(
        _input(), None, search_allowed=False
    )
    # search_allowed=False：不真的调搜索，但仍把"不可用"喂回，模型下一轮收口
    assert search.queries == []
    assert out.kind == "no_reply"


async def test_post_process_hook_applied():
    llm = FakeLLM([_resp(("reply", {"text": "原文"}))])
    out = await BrainRuntime(llm, post_process=lambda t: t + "（").run(_input(), None)
    assert out.reply_text == "原文（"


async def test_runtime_never_raises_on_llm_error():
    class BoomLLM:
        async def chat_with_tools(self, messages, **kwargs):
            raise RuntimeError("api down")

    out = await BrainRuntime(BoomLLM()).run(_input(), None)
    assert out.status == "error"
    assert out.kind == "no_reply"
    assert "api down" in out.error


def test_strip_emoji_unit():
    assert strip_emoji("好的🍄喵～") == "好的喵～"
    assert strip_emoji("👍👍") == ""
    assert strip_emoji("normal text") == "normal text"


def test_mention_streak_hint_appears_above_threshold():
    """被连续 cue 次数达到软阈值时，user_prompt 里该出现提示模型收着点的句子。"""
    rt = BrainRuntime(FakeLLM([]))
    below = rt._build_messages(
        _input(is_mentioned=True, mention_streak=MENTION_STREAK_HINT_THRESHOLD - 1), None
    )
    assert "连续被 cue" not in below[1]["content"]

    above = rt._build_messages(
        _input(is_mentioned=True, mention_streak=MENTION_STREAK_HINT_THRESHOLD), None
    )
    assert "连续被 cue" in above[1]["content"]
    assert str(MENTION_STREAK_HINT_THRESHOLD) in above[1]["content"]


def test_mention_streak_hint_not_shown_for_ambient():
    """mention_streak 只对 mention 触发生效；ambient 不管计数多高都不该出现这条提示。"""
    rt = BrainRuntime(FakeLLM([]))
    msgs = rt._build_messages(
        _input(is_mentioned=False, mention_streak=99), None
    )
    assert "连续被 cue" not in msgs[1]["content"]


def test_carried_mentions_are_named_in_mention_prompt():
    """被去抖顶掉的那几条冲着她来的消息，要在 prompt 里点名让模型一起回应。"""
    rt = BrainRuntime(FakeLLM([]))
    plain = rt._build_messages(_input(content="那柚子呢", is_mentioned=True), None)
    assert "还没回过" not in plain[1]["content"]

    agent_input = _input(content="那柚子呢", is_mentioned=True)
    agent_input.carried_mentions = ["Alice: 菇菇明天来吗"]
    msgs = rt._build_messages(agent_input, None)
    assert "- Alice: 菇菇明天来吗" in msgs[1]["content"]
    assert "一起接住" in msgs[1]["content"]
    assert "冲着你来的消息" in msgs[1]["content"]


def test_carried_mentions_ignored_for_ambient():
    rt = BrainRuntime(FakeLLM([]))
    agent_input = _input(content="今天好热")
    agent_input.carried_mentions = ["Alice: 菇菇明天来吗"]
    msgs = rt._build_messages(agent_input, None)
    assert "还没回过" not in msgs[1]["content"]
    assert "最新消息: 今天好热" in msgs[1]["content"]
