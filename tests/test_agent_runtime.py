"""Tests for AgentRuntime v1."""

import asyncio
from datetime import datetime
import importlib.util
import json
import os
import sys
import tempfile
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import (
    AgentContextAssembler,
    AgentInput,
    AgentOutcome,
    AgentOutcomeKind,
    AgentRuntime,
    AgentTraceRecorder,
    BrainEffect,
    BrainResult,
    BrainShadowComparisonRecorder,
)
from chat.brain.planner import ActionType, PlannerDecision
from chat.context.context_builder import BotState, ContextBuilder
from chat.mood.mood_manager import MoodManager
from chat.mood.mood_manager import Mood
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator, ReplyStyle


ai_chat_spec = importlib.util.spec_from_file_location(
    "ai_chat_test_module",
    os.path.join(ROOT, "src", "cogs", "ai_chat.py"),
)
ai_chat_module = importlib.util.module_from_spec(ai_chat_spec)
assert ai_chat_spec and ai_chat_spec.loader
ai_chat_spec.loader.exec_module(ai_chat_module)
AIChatCog = ai_chat_module.AIChatCog


class FakePlanner:
    def __init__(self, decision: PlannerDecision):
        self.decision = decision
        self.contexts = []

    async def decide_action(
        self,
        context,
        is_mentioned=False,
        fallback_enabled=True,
        search_allowed=None,
    ):
        self.contexts.append(context)
        self.search_allowed = search_allowed
        return self.decision


class FakeEngine:
    def __init__(self):
        self.prompts = []

    async def generate_reply(self, prompt, session=None):
        self.prompts.append(prompt)
        return " raw reply "


class FailingEngine:
    async def generate_reply(self, prompt, session=None):
        raise RuntimeError("llm exploded")


class FakeSessionManager:
    def __init__(self):
        self.saved = []

    async def get_session_async(self, user_id):
        return {"messages": []}

    async def save_session_async(self, user_id, session):
        self.saved.append((user_id, session))


class FakeMemoryRecall:
    def __init__(self, items):
        self.items = items
        self.calls = []

    async def retrieve(self, **kwargs):
        self.calls.append(kwargs)
        return self.items


class FailingMemoryRecall:
    async def retrieve(self, **kwargs):
        raise RuntimeError("memory down")


class FakeSnippet:
    def __init__(self, text):
        self.text = text

    def format_for_prompt(self):
        return self.text


class FakeKnowledge:
    def __init__(self, items):
        self.items = items
        self.calls = []

    async def retrieve(self, query, guild_id, *, limit=3):
        self.calls.append((query, guild_id, limit))
        return [FakeSnippet(item) for item in self.items]


class FailingKnowledge:
    async def retrieve(self, query, guild_id, *, limit=3):
        raise RuntimeError("knowledge down")


class FakeSearchResult:
    query = "舞萌 活动"
    summary = "今天有活动"
    sources = ["https://example.test"]
    failed_reason = ""

    @property
    def ok(self):
        return True

    def format_for_prompt(self):
        return "搜索摘要：今天有活动 来源：https://example.test"


class FakeSearchTool:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    async def search_for_reply(self, query, guild_id):
        self.calls.append((query, guild_id))
        if self.ok:
            return FakeSearchResult()
        return SimpleNamespace(
            query=query,
            ok=False,
            summary="",
            sources=[],
            failed_reason="no_reliable_result",
        )


class CollectingTraceRecorder:
    def __init__(self, should_raise=False):
        self.should_raise = should_raise
        self.traces = []

    def record(self, trace):
        if self.should_raise:
            raise RuntimeError("trace disk full")
        self.traces.append(trace.to_dict())


class FakeShadowBrain:
    def __init__(self, result=None, *, should_raise=False):
        self.result = result or BrainResult(
            effects=[BrainEffect(type="reply", args={"text": "shadow reply"})],
            latency_ms=12,
        )
        self.should_raise = should_raise
        self.calls = []

    async def run_shadow(self, agent_input, agent_context):
        self.calls.append((agent_input, agent_context))
        if self.should_raise:
            raise RuntimeError("shadow exploded")
        return self.result


class NotifyingShadowRecorder(BrainShadowComparisonRecorder):
    def __init__(self, path):
        super().__init__(path)
        self.done = asyncio.Event()

    def record(self, legacy_trace, shadow):
        super().record(legacy_trace, shadow)
        self.done.set()


def agent_input(content="今天舞萌有活动吗") -> AgentInput:
    return AgentInput(
        guild_id=10,
        channel_id=20,
        user_id=30,
        bot_user_id=999,
        content=content,
        guild_name="Guild",
        channel_name="general",
        has_image=False,
        has_link=False,
        message_length=len(content),
    )


def mention_input(content="就这个啊，你觉得这个怎么样") -> AgentInput:
    item = agent_input(content)
    item.is_mentioned = True
    item.trigger_type = "mention"
    item.has_image = True
    return item


def recent_message(content="今天舞萌有活动吗"):
    msg_obj = SimpleNamespace(
        author=SimpleNamespace(display_name="Alice"),
        reference=None,
    )
    return [(datetime.now().timestamp(), 30, content, False, False, msg_obj)]


def runtime_for(
    decision,
    *,
    search_tool=None,
    memory=None,
    knowledge=None,
    trace_recorder=None,
    search_action_enabled=True,
    search_action_only_mentioned=False,
    engine=None,
    shadow_brain=None,
    shadow_comparison_recorder=None,
):
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory,
        knowledge_service=knowledge,
        active_memory_recall=True,
        memory_recall_limit=3,
    )
    engine = engine or FakeEngine()
    runtime = AgentRuntime(
        context_assembler=assembler,
        planner=FakePlanner(decision),
        ai_engine=engine,
        session_manager=FakeSessionManager(),
        reply_generator=ReplyGenerator(bot_name="菇菇"),
        reaction_selector=ReactionSelector(),
        mood_manager=MoodManager(),
        search_tool_service=search_tool,
        trace_recorder=trace_recorder,
        shadow_brain=shadow_brain,
        shadow_comparison_recorder=shadow_comparison_recorder,
        search_action_enabled=search_action_enabled,
        search_action_only_mentioned=search_action_only_mentioned,
        post_process_reply=lambda text: text.strip(),
    )
    return runtime, engine


async def test_context_assembler_injects_memory_and_knowledge():
    memory = FakeMemoryRecall(["Alice: 之前说过舞萌活动"])
    knowledge = FakeKnowledge(["舞萌活动: approved knowledge"])
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory,
        knowledge_service=knowledge,
        active_memory_recall=True,
        memory_recall_limit=3,
    )

    context = await assembler.build(
        agent_input(),
        recent_message(),
        BotState(),
    )

    assert context.memory_snippets == ["Alice: 之前说过舞萌活动"]
    assert context.knowledge_snippets == ["舞萌活动: approved knowledge"]
    assert context.conversation.memory_snippets == context.memory_snippets
    assert context.conversation.knowledge_snippets == context.knowledge_snippets


async def test_context_assembler_preserves_visual_context_when_stripping_mentions():
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=None,
        knowledge_service=None,
    )
    context = await assembler.build(
        mention_input(),
        recent_message("<@999> 就这个啊，你觉得这个怎么样 [图：mushBot应用机器人在线呢]"),
        BotState(),
    )
    latest = context.conversation.recent_messages[-1].content
    assert latest.startswith("就这个啊，你觉得这个怎么样")
    assert "[图：mushBot应用机器人在线呢]" in latest


async def test_context_assembler_respects_disabled_memory():
    memory = FakeMemoryRecall(["should not be used"])
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory,
        knowledge_service=None,
        active_memory_recall=False,
    )
    context = await assembler.build(agent_input(), recent_message(), BotState())
    assert context.memory_snippets == []
    assert memory.calls == []


async def test_context_assembler_records_retrieval_errors():
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=FailingMemoryRecall(),
        knowledge_service=FailingKnowledge(),
        active_memory_recall=True,
    )
    context = await assembler.build(agent_input(), recent_message(), BotState())
    assert context.memory_snippets == []
    assert context.knowledge_snippets == []
    assert "memory down" in context.context_errors["memory"]
    assert "knowledge down" in context.context_errors["knowledge"]


async def test_runtime_reply_react_no_reply_and_search():
    reply_runtime, reply_engine = runtime_for(
        PlannerDecision(ActionType.REPLY, "reply", confidence=0.9)
    )
    reply = await reply_runtime.handle_message(
        agent_input("舞萌怎么玩"),
        recent_messages=recent_message("舞萌怎么玩"),
        bot_state=BotState(),
    )
    assert reply.kind == AgentOutcomeKind.REPLY
    assert reply.should_send is True
    assert reply.reply_text == "raw reply"
    assert reply_engine.prompts

    react_runtime, _ = runtime_for(PlannerDecision(ActionType.REACT, "react"))
    react = await react_runtime.handle_message(
        agent_input("哈哈"),
        recent_messages=recent_message("哈哈"),
        bot_state=BotState(),
    )
    assert react.kind == AgentOutcomeKind.REACT
    assert react.reaction

    silent_runtime, _ = runtime_for(PlannerDecision(ActionType.NO_REPLY, "silent"))
    silent = await silent_runtime.handle_message(
        agent_input("ok"),
        recent_messages=recent_message("ok"),
        bot_state=BotState(),
    )
    assert silent.kind == AgentOutcomeKind.NO_REPLY
    assert silent.should_send is False

    search_tool = FakeSearchTool(ok=True)
    search_runtime, search_engine = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="舞萌 活动"),
        search_tool=search_tool,
    )
    search = await search_runtime.handle_message(
        agent_input(),
        recent_messages=recent_message(),
        bot_state=BotState(),
    )
    assert search.kind == AgentOutcomeKind.REPLY
    assert search_tool.calls == [("舞萌 活动", 10)]
    assert "搜索摘要" in search_engine.prompts[-1]

    failed_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="missing"),
        search_tool=FakeSearchTool(ok=False),
    )
    failed = await failed_runtime.handle_message(
        agent_input(),
        recent_messages=recent_message(),
        bot_state=BotState(),
    )
    assert failed.kind == AgentOutcomeKind.NO_REPLY
    assert failed.should_send is False

    mentioned_failed_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="missing"),
        search_tool=FakeSearchTool(ok=False),
    )
    mentioned_input = agent_input()
    mentioned_input.is_mentioned = True
    mentioned_input.trigger_type = "mention"
    mentioned_failed = await mentioned_failed_runtime.handle_message(
        mentioned_input,
        recent_messages=recent_message(),
        bot_state=BotState(),
    )
    assert mentioned_failed.kind == AgentOutcomeKind.REPLY
    assert "没找到靠谱来源" in mentioned_failed.reply_text


async def test_mention_reply_prompt_includes_current_image_description():
    runtime, engine = runtime_for(PlannerDecision(ActionType.REPLY, "mention reply"))
    reply = await runtime.handle_message(
        mention_input("就这个啊，你觉得这个怎么样"),
        recent_messages=recent_message("<@999> 就这个啊，你觉得这个怎么样 [图：mushBot应用机器人在线呢]"),
        bot_state=BotState(),
    )
    assert reply.kind == AgentOutcomeKind.REPLY
    assert "这条消息的图片内容：mushBot应用机器人在线呢" in engine.prompts[-1]
    assert "[图：mushBot应用机器人在线呢]" in engine.prompts[-1]


def test_reply_style_softens_annoyed_and_image_cases():
    generator = ReplyGenerator(bot_name="菇菇")
    context = ContextBuilder(bot_name="菇菇").build_from_message_data(
        recent_message("你这个也太怪了"),
        BotState(),
        bot_user_id=999,
    )
    for _ in range(20):
        assert generator.select_style(context, Mood.ANNOYED) != ReplyStyle.SARCASTIC

    image_context = ContextBuilder(bot_name="菇菇").build_from_message_data(
        recent_message("这个颜色怎么样"),
        BotState(),
        bot_user_id=999,
    )
    for _ in range(20):
        assert generator.select_style(
            image_context,
            Mood.ANNOYED,
            message_has_image=True,
        ) != ReplyStyle.MINIMAL

    funny_context = ContextBuilder(bot_name="菇菇").build_from_message_data(
        recent_message("笑死这也太离谱了"),
        BotState(),
        bot_user_id=999,
    )
    styles = {
        generator.select_style(funny_context, Mood.ANNOYED)
        for _ in range(30)
    }
    assert ReplyStyle.FUNNY in styles


async def test_runtime_records_traces_for_all_outcomes():
    recorder = CollectingTraceRecorder()

    for decision in (
        PlannerDecision(ActionType.REPLY, "reply", confidence=0.9),
        PlannerDecision(ActionType.REACT, "react", confidence=0.8),
        PlannerDecision(ActionType.NO_REPLY, "silent", confidence=0.7),
    ):
        runtime, _ = runtime_for(decision, trace_recorder=recorder)
        await runtime.handle_message(
            agent_input("舞萌怎么玩"),
            recent_messages=recent_message("舞萌怎么玩"),
            bot_state=BotState(),
        )

    search_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="舞萌 活动"),
        search_tool=FakeSearchTool(ok=True),
        trace_recorder=recorder,
    )
    await search_runtime.handle_message(agent_input(), recent_messages=recent_message(), bot_state=BotState())

    failed_runtime, _ = runtime_for(
        PlannerDecision(ActionType.REPLY, "reply"),
        trace_recorder=recorder,
        engine=FailingEngine(),
    )
    failed = await failed_runtime.handle_message(
        agent_input("会炸吗"),
        recent_messages=recent_message("会炸吗"),
        bot_state=BotState(),
    )

    assert failed.kind == AgentOutcomeKind.FAILED
    assert [trace["outcome"]["kind"] for trace in recorder.traces] == [
        "reply",
        "react",
        "no_reply",
        "reply",
        "failed",
    ]
    search_trace = recorder.traces[3]
    assert search_trace["search"]["query"] == "舞萌 活动"
    assert search_trace["search"]["ok"] is True
    assert search_trace["decision"]["action"] == "search"
    failed_trace = recorder.traces[-1]
    assert failed_trace["outcome"]["failure_reason"] == "llm exploded"


async def test_runtime_trace_includes_context_errors_and_jsonl_writer():
    with tempfile.TemporaryDirectory() as temp_dir:
        trace_path = os.path.join(temp_dir, "agent_traces.jsonl")
        runtime, _ = runtime_for(
            PlannerDecision(ActionType.REPLY, "reply"),
            memory=FailingMemoryRecall(),
            knowledge=FailingKnowledge(),
            trace_recorder=AgentTraceRecorder(trace_path),
        )
        outcome = await runtime.handle_message(
            agent_input("舞萌怎么玩"),
            recent_messages=recent_message("舞萌怎么玩"),
            bot_state=BotState(),
        )
        assert outcome.kind == AgentOutcomeKind.REPLY
        with open(trace_path, encoding="utf-8") as handle:
            line = json.loads(handle.readline())
        assert line["input"]["content"] == "舞萌怎么玩"
        assert "memory" in line["context_errors"]
        assert "knowledge" in line["context_errors"]
        assert line["context_summary"]["recent_message_count"] == 1


async def test_runtime_trace_recorder_failure_does_not_affect_outcome():
    runtime, _ = runtime_for(
        PlannerDecision(ActionType.REPLY, "reply"),
        trace_recorder=CollectingTraceRecorder(should_raise=True),
    )
    outcome = await runtime.handle_message(
        agent_input("舞萌怎么玩"),
        recent_messages=recent_message("舞萌怎么玩"),
        bot_state=BotState(),
    )
    assert outcome.kind == AgentOutcomeKind.REPLY


async def test_runtime_records_shadow_comparison_markdown():
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "brain_shadow.md")
        shadow_brain = FakeShadowBrain()
        shadow_recorder = NotifyingShadowRecorder(path)
        runtime, _ = runtime_for(
            PlannerDecision(ActionType.REPLY, "legacy reply", confidence=0.9),
            shadow_brain=shadow_brain,
            shadow_comparison_recorder=shadow_recorder,
        )

        outcome = await runtime.handle_message(
            agent_input("舞萌怎么玩"),
            recent_messages=recent_message("舞萌怎么玩"),
            bot_state=BotState(),
        )

        assert outcome.kind == AgentOutcomeKind.REPLY
        await asyncio.wait_for(shadow_recorder.done.wait(), timeout=1.0)
        assert shadow_brain.calls

        with open(path, encoding="utf-8") as handle:
            content = handle.read()

        assert "# Brain Shadow Comparisons" in content
        assert "legacy: action=`reply`" in content
        assert "brain: status=`ok` primary=`reply`" in content
        assert "`reply` {\"text\": \"shadow reply\"}" in content


async def test_shadow_brain_failure_is_recorded_without_affecting_outcome():
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "brain_shadow.md")
        shadow_recorder = NotifyingShadowRecorder(path)
        runtime, _ = runtime_for(
            PlannerDecision(ActionType.NO_REPLY, "legacy silent", confidence=0.7),
            shadow_brain=FakeShadowBrain(should_raise=True),
            shadow_comparison_recorder=shadow_recorder,
        )

        outcome = await runtime.handle_message(
            agent_input("ok"),
            recent_messages=recent_message("ok"),
            bot_state=BotState(),
        )

        assert outcome.kind == AgentOutcomeKind.NO_REPLY
        await asyncio.wait_for(shadow_recorder.done.wait(), timeout=1.0)
        with open(path, encoding="utf-8") as handle:
            content = handle.read()
        assert "brain: status=`error` primary=`error`" in content
        assert "shadow exploded" in content


async def test_runtime_does_not_search_when_disabled_or_ambient_only_mentioned():
    search_tool = FakeSearchTool(ok=True)
    disabled_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="舞萌 活动"),
        search_tool=search_tool,
        search_action_enabled=False,
    )
    disabled = await disabled_runtime.handle_message(
        agent_input(),
        recent_messages=recent_message(),
        bot_state=BotState(),
    )
    assert disabled.kind == AgentOutcomeKind.REPLY
    assert search_tool.calls == []

    only_mentioned_tool = FakeSearchTool(ok=True)
    ambient_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="舞萌 活动"),
        search_tool=only_mentioned_tool,
        search_action_enabled=True,
        search_action_only_mentioned=True,
    )
    await ambient_runtime.handle_message(agent_input(), recent_messages=recent_message(), bot_state=BotState())
    assert only_mentioned_tool.calls == []

    mention_runtime, _ = runtime_for(
        PlannerDecision(ActionType.SEARCH, "search", tool_query="舞萌 活动"),
        search_tool=only_mentioned_tool,
        search_action_enabled=True,
        search_action_only_mentioned=True,
    )
    mention_input = agent_input()
    mention_input.is_mentioned = True
    mention_input.trigger_type = "mention"
    await mention_runtime.handle_message(
        mention_input,
        recent_messages=recent_message(),
        bot_state=BotState(),
    )
    assert only_mentioned_tool.calls == [("舞萌 活动", 10)]


class FakeChannel:
    def __init__(self):
        self.sent = []
        self.id = 20
        self.name = "general"

    async def send(self, text):
        self.sent.append(text)

    def typing(self):
        """Return a no-op async context manager to satisfy typing_fn usage."""
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def _noop():
            yield

        return _noop()


class FakeMessage:
    def __init__(self, content="hello", mentions=None, id=100):
        self.id = id
        self.content = content
        self.guild = SimpleNamespace(id=10, name="Guild")
        self.channel = FakeChannel()
        self.author = SimpleNamespace(id=30, bot=False, display_name="Alice")
        self.attachments = []
        self.mentions = mentions or []
        self.reference = None
        self.reactions = []

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)


class FakeRuntimeForCog:
    def __init__(self, outcome):
        # outcome 可以是单个 AgentOutcome（每次调用都回同一个，向后兼容），
        # 也可以是一个 list（按调用顺序依次弹出，用于测试连续多次触发的场景）。
        self.outcome = outcome
        self.calls = []
        self.post_process_reply = None

    async def handle_message(self, agent_input, *, recent_messages, bot_state, typing_fn=None):
        self.calls.append((agent_input, recent_messages, bot_state))
        if isinstance(self.outcome, list):
            return self.outcome.pop(0)
        return self.outcome


class AsyncNoop:
    async def record_interaction(self, **kwargs):
        return True


def fake_services(runtime):
    return SimpleNamespace(
        ai_engine=FakeEngine(),
        session_manager=FakeSessionManager(),
        mongo=SimpleNamespace(enabled=False),
        memory_manager=AsyncNoop(),
        user_profiler=AsyncNoop(),
        message_history_repository=None,
        knowledge_service=None,
        knowledge_candidate_service=None,
        memory_recall_service=None,
        search_tool_service=None,
        brain_planner=FakePlanner(PlannerDecision(ActionType.NO_REPLY, "unused")),
        image_describer=None,
        agent_runtime=runtime,
        auto_candidate_learning_enabled=False,
    )


async def test_ai_chat_cog_uses_agent_runtime_for_normal_messages():
    runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text="runtime reply",
            should_send=True,
        )
    )
    bot = SimpleNamespace(user=SimpleNamespace(id=999, mention="<@999>"))
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    cog.MIN_MESSAGES_TO_CONSIDER = 1
    cog.REPLY_COOLDOWN_SECONDS = 0

    message = FakeMessage("今天舞萌有活动吗")
    await cog.on_message(message)

    assert runtime.calls
    assert runtime.calls[0][0].content == "今天舞萌有活动吗"
    assert message.channel.sent == ["runtime reply"]

    react_runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.REACT,
            reaction="👀",
            should_send=True,
        )
    )
    react_cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(react_runtime))
    react_cog.MIN_MESSAGES_TO_CONSIDER = 1
    react_cog.REPLY_COOLDOWN_SECONDS = 0
    react_message = FakeMessage("look")
    await react_cog.on_message(react_message)
    assert react_message.reactions == ["👀"]

    silent_runtime = FakeRuntimeForCog(AgentOutcome.no_reply())
    silent_cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(silent_runtime))
    silent_cog.MIN_MESSAGES_TO_CONSIDER = 1
    silent_message = FakeMessage("ok")
    await silent_cog.on_message(silent_message)
    assert silent_message.channel.sent == []


async def test_ai_chat_cog_boundary_cases_for_runtime():
    runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text="should not send",
            should_send=True,
        )
    )
    bot = SimpleNamespace(user=SimpleNamespace(id=999, mention="<@999>"))
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    cog.MIN_MESSAGES_TO_CONSIDER = 1
    cog.REPLY_COOLDOWN_SECONDS = 60
    cog.last_reply_times[(10, 20)] = datetime.now().timestamp()
    message = FakeMessage("今天舞萌有活动吗")
    await cog.on_message(message)
    assert runtime.calls == []
    assert message.channel.sent == []

    failed_runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.FAILED,
            failure_reason="runtime failed",
            should_send=False,
        )
    )
    failed_cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(failed_runtime))
    failed_cog.MIN_MESSAGES_TO_CONSIDER = 1
    failed_cog.REPLY_COOLDOWN_SECONDS = 0
    failed_message = FakeMessage("今天舞萌有活动吗")
    await failed_cog.on_message(failed_message)
    assert failed_runtime.calls
    assert failed_message.channel.sent == []
    assert failed_message.reactions == []


async def test_ai_chat_cog_migrates_non_empty_mentions_to_runtime():
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text="mention reply",
            should_send=True,
        )
    )
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    mention_message = FakeMessage("<@999> 今天舞萌有活动吗", mentions=[bot_user])
    await cog.on_message(mention_message)

    assert runtime.calls
    agent_input_arg = runtime.calls[0][0]
    assert agent_input_arg.is_mentioned is True
    assert agent_input_arg.trigger_type == "mention"
    assert agent_input_arg.content == "今天舞萌有活动吗"
    assert mention_message.channel.sent == ["mention reply"]


async def test_ai_chat_cog_keeps_empty_mentions_outside_runtime():
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(AgentOutcome.no_reply())
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    empty_message = FakeMessage("<@999>", mentions=[bot_user])
    await cog.on_message(empty_message)
    assert runtime.calls == []
    assert empty_message.channel.sent == []

    cog.EMPTY_MENTION_THRESHOLD = 2
    first = FakeMessage("<@999>", mentions=[bot_user])
    second = FakeMessage("<@999>", mentions=[bot_user])
    await cog.on_message(first)
    await cog.on_message(second)
    assert runtime.calls == []
    special_replies = first.channel.sent + second.channel.sent
    assert special_replies and special_replies[0] in ["何意味", "？？？", "？", "要干嘘", "这是何意味"]


async def test_ai_chat_cog_treats_bot_name_text_as_mention():
    """只在文字里打"菇菇"的名字、没真的 @ 到她，也该走 mention 判断路径（不是 ambient）。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(
        AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text="name mention reply",
            should_send=True,
        )
    )
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    named_message = FakeMessage("菇菇快点说这是谁", mentions=[])
    await cog.on_message(named_message)

    assert runtime.calls
    agent_input_arg = runtime.calls[0][0]
    assert agent_input_arg.is_mentioned is True
    assert agent_input_arg.trigger_type == "mention"
    # 没有真实 <@id> token，_strip_bot_mention 是 no-op，名字文本原样保留
    assert agent_input_arg.content == "菇菇快点说这是谁"
    assert named_message.channel.sent == ["name mention reply"]


async def test_ai_chat_cog_ambient_message_without_name_or_mention_stays_ambient():
    """既没真 @、文字里也没提到"菇菇"的普通消息，应该继续走 ambient 插话路径。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(AgentOutcome.no_reply())
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    cog.MIN_MESSAGES_TO_CONSIDER = 1
    cog.REPLY_COOLDOWN_SECONDS = 0

    message = FakeMessage("今天舞萌有活动吗", mentions=[])
    await cog.on_message(message)

    assert runtime.calls
    agent_input_arg = runtime.calls[0][0]
    assert agent_input_arg.is_mentioned is False
    assert agent_input_arg.trigger_type == "ambient"


async def test_mention_streak_increments_and_passed_to_agent_input():
    """连续被 cue 触发文字回复，streak 逐次 +1，且当前值会喂进下一次的 AgentInput。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    outcomes = [
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text=f"r{i}", should_send=True)
        for i in range(4)
    ]
    runtime = FakeRuntimeForCog(outcomes)
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    for i in range(4):
        msg = FakeMessage(f"<@999> 第{i}条", mentions=[bot_user], id=200 + i)
        await cog.on_message(msg)

    assert len(runtime.calls) == 4
    assert [call[0].mention_streak for call in runtime.calls] == [0, 1, 2, 3]
    assert cog.mention_streak[(10, 20)] == 4


async def test_mention_streak_resets_on_react_and_no_reply():
    """被 cue 时选 react 或 stay_silent 是"自己收住了"，应立刻清零连发计数。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    outcomes = [
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="r0", should_send=True),
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="r1", should_send=True),
        AgentOutcome(kind=AgentOutcomeKind.REACT, reaction="👀", should_send=True),
    ]
    runtime = FakeRuntimeForCog(outcomes)
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    for i in range(3):
        msg = FakeMessage(f"<@999> 第{i}条", mentions=[bot_user], id=300 + i)
        await cog.on_message(msg)

    assert cog.mention_streak[(10, 20)] == 0


async def test_mention_debounce_drops_stale_trigger_when_newer_arrives():
    """短时间内同一频道有两条消息都触发了 mention（哪怕只是名字文本 mention，
    没真 @），旧的那条应该被放弃，只让最新一条真正调用 LLM 并发送——
    不该逐条抢答、各自答各自的，那样会炸出好几条互不相关的回复。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="最新这条的回复", should_send=True)
    )
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))

    delays = iter([0.2, 0.01])
    ai_chat_module.random.uniform = lambda _start, _end: next(delays)

    msg1 = FakeMessage("菇菇你看这个呆呆柚子", mentions=[], id=500)
    msg2 = FakeMessage("菇菇你觉得这个叫谁呀", mentions=[], id=501)

    task1 = asyncio.create_task(cog.on_message(msg1))
    await asyncio.sleep(0)  # 让 task1 先跑到它自己的 sleep(0.2) 那一步，完成登记
    await cog.on_message(msg2)  # 同步跑完：登记为最新，sleep(0.01) 后真正触发
    await task1  # 等 msg1 的 0.2s 延迟结束，它此时发现自己已经不是最新的了

    assert len(runtime.calls) == 1
    assert runtime.calls[0][0].content == "菇菇你觉得这个叫谁呀"
    assert msg2.channel.sent == ["最新这条的回复"]
    assert msg1.channel.sent == []
    # 被顶掉的那条不能石沉大海：由顶掉它的这条带着一起回应。
    assert runtime.calls[0][0].carried_mentions == ["Alice: 菇菇你看这个呆呆柚子"]
    # 回应完就清掉，不会拖到下一次无关的 mention 里。
    assert cog._carried_mentions((10, 20), own_message_id=0) == []


async def test_pending_mention_is_not_superseded_by_ambient_chatter():
    """复现真实事故的另一半：一条真 @ 的提问还在等延迟，这期间别人随口说了一句没 @ 的话。
    后到的那句不能把提问顶掉（顶掉的话接手的是 ambient 决策，默认沉默，提问就没人答了），
    也不能自己再单独答一遍——让 mention 那次回应去答，它的上下文里看得到后到的这句。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="mention 的回复", should_send=True)
    )
    services = fake_services(runtime)
    services.agent_trace_recorder = CollectingTraceRecorder()
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=services)
    cog.MIN_MESSAGES_TO_CONSIDER = 1
    cog.REPLY_COOLDOWN_SECONDS = 0

    ai_chat_module.random.uniform = lambda _start, _end: 0.2  # mention 路径的延迟

    mention_msg = FakeMessage("<@999> 知不知道柚子呀", mentions=[bot_user], id=600)
    ambient_msg = FakeMessage("柚子很可爱的", mentions=[], id=601)

    task1 = asyncio.create_task(cog.on_message(mention_msg))
    await asyncio.sleep(0)  # 让 mention 路径先跑到它自己的 sleep(0.2) 那一步，完成登记
    await cog.on_message(ambient_msg)  # 有 mention 在处理：这条让路，不单独决策
    await task1

    assert len(runtime.calls) == 1
    agent_input, recent, _bot_state = runtime.calls[0]
    assert agent_input.is_mentioned is True
    assert agent_input.content == "知不知道柚子呀"
    assert "柚子很可爱的" in [record[2] for record in recent]
    assert mention_msg.channel.sent == ["mention 的回复"]
    assert ambient_msg.channel.sent == []
    # 让路这件事要在 trace 里查得到。
    dropped = [t for t in services.agent_trace_recorder.traces if t["outcome"]["kind"] == "dropped"]
    assert [t["decision"]["reasoning"] for t in dropped] == ["deferred_to_pending_mention"]
    assert dropped[0]["input"]["content"] == "柚子很可爱的"
    # 处理完就解除，之后的 ambient 照常走自己的决策。
    assert cog._mentions_in_flight[(10, 20)] == 0


async def test_ignored_empty_mention_does_not_supersede_pending_mention():
    """有人 @ 她提问，紧接着另一个人发了个会被忽略的纯 @——纯 @ 自己不答，
    也不该把前面那条在等的提问顶掉。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="答了", should_send=True)
    )
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0.05

    question = FakeMessage("<@999> 明天几点集合", mentions=[bot_user], id=700)
    bare_ping = FakeMessage("<@999>", mentions=[bot_user], id=701)

    task1 = asyncio.create_task(cog.on_message(question))
    await asyncio.sleep(0)
    await cog.on_message(bare_ping)
    await task1

    assert len(runtime.calls) == 1
    assert runtime.calls[0][0].content == "明天几点集合"
    assert question.channel.sent == ["答了"]


async def test_dropped_reply_after_generation_is_traced():
    """已经生成好、但发送前被更新的触发顶掉的回复，要带着原文进 trace。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    runtime = FakeRuntimeForCog(AgentOutcome.no_reply())
    services = fake_services(runtime)
    services.agent_trace_recorder = CollectingTraceRecorder()
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=services)

    stale = FakeMessage("今天好热", mentions=[], id=800)
    cog._init_channel_state((10, 20))
    cog._pending_reply_latest[(10, 20)] = 801  # 已经有更新的触发登记了
    await cog._handle_agent_outcome(
        stale,
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text="是挺热的", should_send=True),
        (10, 20),
    )

    assert stale.channel.sent == []
    assert len(services.agent_trace_recorder.traces) == 1
    trace = services.agent_trace_recorder.traces[0]
    assert trace["outcome"]["kind"] == "dropped"
    assert trace["outcome"]["reply_text"] == "是挺热的"
    assert trace["decision"]["reasoning"] == "superseded_after_generation"


async def test_context_assembler_rewrites_trigger_message_not_the_latest_one():
    """mention 回复前有几秒延迟，这期间别人说的话排在触发消息后面。
    剥掉 @ 的内容要写回触发消息本身，不能把别人那条盖掉。"""
    assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=None,
        knowledge_service=None,
    )
    now = datetime.now().timestamp()

    def record(message_id, user_id, name, content):
        msg_obj = SimpleNamespace(
            id=message_id, author=SimpleNamespace(display_name=name), reference=None, mentions=[]
        )
        return (now, user_id, content, False, False, msg_obj)

    trigger = mention_input("明天几点集合")
    trigger.message_id = 900
    context = await assembler.build(
        trigger,
        [
            record(900, 30, "Alice", "<@999> 明天几点集合"),
            record(901, 31, "Bob", "我也想知道"),
        ],
        BotState(),
    )

    contents = [m.content for m in context.conversation.recent_messages]
    assert contents == ["明天几点集合", "我也想知道"]


async def test_mention_floor_blocks_pathological_burst():
    """超过硬阈值后，极短时间内的下一次 mention 直接跳过，不再调用 runtime。"""
    bot_user = SimpleNamespace(id=999, mention="<@999>")
    bot = SimpleNamespace(user=bot_user)
    total = 8  # 超过默认 MENTION_STREAK_HARD_CAP=6
    outcomes = [
        AgentOutcome(kind=AgentOutcomeKind.REPLY, reply_text=f"r{i}", should_send=True)
        for i in range(total)
    ]
    runtime = FakeRuntimeForCog(outcomes)
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(runtime))
    ai_chat_module.random.uniform = lambda _start, _end: 0

    for i in range(total):
        msg = FakeMessage(f"<@999> 第{i}条", mentions=[bot_user], id=400 + i)
        await cog.on_message(msg)

    # 正常 1 对 1 问答不会碰到这个阈值；这里是故意制造的病态连发，第
    # MENTION_STREAK_HARD_CAP+1 次起应该被地板冷却挡住，不再触达 runtime。
    assert len(runtime.calls) == cog.MENTION_STREAK_HARD_CAP


def test_ai_chat_cog_softens_rejecting_replies():
    bot = SimpleNamespace(user=SimpleNamespace(id=999, mention="<@999>"))
    cog = AIChatCog(bot, SimpleNamespace(data_dir="data"), services=fake_services(FakeRuntimeForCog(AgentOutcome.no_reply())))
    cog.tics = []

    assert cog._soften_rejecting_reply("行行行，我不管了！") == "行吧行吧，我接着看"
    assert cog._soften_rejecting_reply("你爱吃就吃") == "行行行，算你会吃"
    assert cog._soften_rejecting_reply("随便你") == "行吧，算你有理"
    assert cog._soften_rejecting_reply("笑死，算你会吃") == "笑死，算你会吃"


def _gate_cog():
    bot = SimpleNamespace(user=SimpleNamespace(id=999, mention="<@999>"))
    return AIChatCog(
        bot, SimpleNamespace(data_dir="data"),
        services=fake_services(FakeRuntimeForCog(AgentOutcome.no_reply())),
    )


def test_claim_reply_dedups_same_message():
    """同一条消息只能被回应一次（防一条消息回好几遍）。"""
    cog = _gate_cog()
    cog.REPLY_COOLDOWN_SECONDS = 0
    ck = (1, 2)
    assert cog._claim_reply(100, ck) is True
    assert cog._claim_reply(100, ck) is False   # 同消息第二次 → 挡
    assert cog._claim_reply(101, ck) is True    # 不同消息 → 放行


def test_claim_reply_channel_cooldown():
    """冷却内不同消息也不再发；mention 豁免检查但仍占位。"""
    cog = _gate_cog()
    cog.REPLY_COOLDOWN_SECONDS = 999
    ck = (1, 2)
    assert cog._claim_reply(100, ck) is True     # 占位 + 设冷却
    assert cog._claim_reply(101, ck) is False    # 不同消息但在冷却内 → 挡
    assert cog._claim_reply(102, ck, check_cooldown=False) is True  # mention 豁免


def test_claim_reply_react_does_not_lock_cooldown():
    """表情反应只占该消息、不锁频道冷却，后续文字回复不受影响。"""
    cog = _gate_cog()
    cog.REPLY_COOLDOWN_SECONDS = 999
    ck = (1, 2)
    assert cog._claim_reply(100, ck, check_cooldown=False, set_cooldown=False) is True
    assert cog._claim_reply(101, ck) is True     # 没被冷却挡住


def test_claim_reply_cache_is_bounded():
    """已回应消息缓存有界，不会无限增长。"""
    cog = _gate_cog()
    cog.REPLY_COOLDOWN_SECONDS = 0
    cog._RESPONDED_CACHE_MAX = 5
    for i in range(50):
        assert cog._claim_reply(i, (1, 2)) is True
    assert len(cog._responded_message_ids) <= 5


def main():
    asyncio.run(test_context_assembler_injects_memory_and_knowledge())
    asyncio.run(test_context_assembler_preserves_visual_context_when_stripping_mentions())
    asyncio.run(test_context_assembler_respects_disabled_memory())
    asyncio.run(test_context_assembler_records_retrieval_errors())
    asyncio.run(test_runtime_reply_react_no_reply_and_search())
    asyncio.run(test_mention_reply_prompt_includes_current_image_description())
    test_reply_style_softens_annoyed_and_image_cases()
    asyncio.run(test_runtime_records_traces_for_all_outcomes())
    asyncio.run(test_runtime_trace_includes_context_errors_and_jsonl_writer())
    asyncio.run(test_runtime_trace_recorder_failure_does_not_affect_outcome())
    asyncio.run(test_runtime_records_shadow_comparison_markdown())
    asyncio.run(test_shadow_brain_failure_is_recorded_without_affecting_outcome())
    asyncio.run(test_runtime_does_not_search_when_disabled_or_ambient_only_mentioned())
    asyncio.run(test_ai_chat_cog_uses_agent_runtime_for_normal_messages())
    asyncio.run(test_ai_chat_cog_boundary_cases_for_runtime())
    asyncio.run(test_ai_chat_cog_migrates_non_empty_mentions_to_runtime())
    asyncio.run(test_ai_chat_cog_keeps_empty_mentions_outside_runtime())
    test_ai_chat_cog_softens_rejecting_replies()
    print("Agent runtime tests passed")


if __name__ == "__main__":
    main()
