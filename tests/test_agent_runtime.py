"""Tests for AgentRuntime v1."""

import asyncio
from datetime import datetime
import importlib.util
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import (
    AgentContextAssembler,
    AgentInput,
    AgentOutcome,
    AgentOutcomeKind,
    AgentRuntime,
)
from chat.brain.planner import ActionType, PlannerDecision
from chat.context.context_builder import BotState
from chat.mood.mood_manager import MoodManager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator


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

    async def decide_action(self, context, is_mentioned=False, fallback_enabled=True):
        self.contexts.append(context)
        return self.decision


class FakeEngine:
    def __init__(self):
        self.prompts = []

    async def generate_reply(self, prompt, session=None):
        self.prompts.append(prompt)
        return " raw reply "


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


class FakeSearchResult:
    ok = True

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
        return SimpleNamespace(ok=False)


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


def recent_message(content="今天舞萌有活动吗"):
    msg_obj = SimpleNamespace(
        author=SimpleNamespace(display_name="Alice"),
        reference=None,
    )
    return [(datetime.now().timestamp(), 30, content, False, False, msg_obj)]


def runtime_for(decision, *, search_tool=None, memory=None, knowledge=None):
    assembler = AgentContextAssembler(
        ai_chat_module.ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory,
        knowledge_service=knowledge,
        active_memory_recall=True,
        memory_recall_limit=3,
    )
    engine = FakeEngine()
    runtime = AgentRuntime(
        context_assembler=assembler,
        planner=FakePlanner(decision),
        ai_engine=engine,
        session_manager=FakeSessionManager(),
        reply_generator=ReplyGenerator(bot_name="菇菇"),
        reaction_selector=ReactionSelector(),
        mood_manager=MoodManager(),
        search_tool_service=search_tool,
        post_process_reply=lambda text: text.strip(),
    )
    return runtime, engine


async def test_context_assembler_injects_memory_and_knowledge():
    memory = FakeMemoryRecall(["Alice: 之前说过舞萌活动"])
    knowledge = FakeKnowledge(["舞萌活动: approved knowledge"])
    assembler = AgentContextAssembler(
        ai_chat_module.ContextBuilder(bot_name="菇菇"),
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


async def test_context_assembler_respects_disabled_memory():
    memory = FakeMemoryRecall(["should not be used"])
    assembler = AgentContextAssembler(
        ai_chat_module.ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory,
        knowledge_service=None,
        active_memory_recall=False,
    )
    context = await assembler.build(agent_input(), recent_message(), BotState())
    assert context.memory_snippets == []
    assert memory.calls == []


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
    assert failed.kind == AgentOutcomeKind.REPLY
    assert "没找到靠谱来源" in failed.reply_text


class FakeChannel:
    def __init__(self):
        self.sent = []
        self.id = 20
        self.name = "general"

    async def send(self, text):
        self.sent.append(text)


class FakeMessage:
    def __init__(self, content="hello"):
        self.id = 100
        self.content = content
        self.guild = SimpleNamespace(id=10, name="Guild")
        self.channel = FakeChannel()
        self.author = SimpleNamespace(id=30, bot=False, display_name="Alice")
        self.attachments = []
        self.mentions = []
        self.reference = None
        self.reactions = []

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)


class FakeRuntimeForCog:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []
        self.post_process_reply = None

    async def handle_message(self, agent_input, *, recent_messages, bot_state):
        self.calls.append((agent_input, recent_messages, bot_state))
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


def main():
    asyncio.run(test_context_assembler_injects_memory_and_knowledge())
    asyncio.run(test_context_assembler_respects_disabled_memory())
    asyncio.run(test_runtime_reply_react_no_reply_and_search())
    asyncio.run(test_ai_chat_cog_uses_agent_runtime_for_normal_messages())
    print("Agent runtime tests passed")


if __name__ == "__main__":
    main()
