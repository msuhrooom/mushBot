"""Tests for the Phase 2 live tool-calling loop (BrainRuntime).

全部用假 LLMClient，不触网。验证：终止工具收尾、search 多轮喂回、副作用执行、
reply 去 emoji、纯文本兜底、轮数上限。
"""

import sys
from types import SimpleNamespace

sys.path.insert(0, "src")

from chat.agent.brain_runtime import BrainRuntime, strip_emoji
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
    def __init__(self, responses):
        self.responses = list(responses)
        self.message_history = []  # 每次调用时收到的 messages 快照

    async def chat_with_tools(self, messages, **kwargs):
        self.message_history.append(list(messages))
        return self.responses.pop(0)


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


def _input(content="hi", is_mentioned=False, guild_id=1):
    return SimpleNamespace(content=content, is_mentioned=is_mentioned, guild_id=guild_id)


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
