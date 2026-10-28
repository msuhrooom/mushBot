"""Tests for active memory recall and search planner/tool behavior."""

import asyncio
from datetime import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))

from chat.brain.planner import ActionType, BrainPlanner
from chat.context.context_builder import BotState, ConversationContext, MessageContext
from chat.knowledge.knowledge_searcher import Knowledge
from services.memory_manager import MemoryImportance, MemoryManager
from services.memory_recall import MemoryRecallService
from services.search_tool import SearchToolService


def context_for(content: str) -> ConversationContext:
    return ConversationContext(
        recent_messages=[
            MessageContext(
                author_name="Alice",
                author_id=1,
                content=content,
                timestamp=datetime.now(),
            )
        ],
        bot_state=BotState(),
    )


async def test_memory_recall_current_user_only():
    manager = MemoryManager()
    recall = MemoryRecallService(manager)

    await manager.record_interaction(
        user_id=1,
        content="Alice: 我最近在打舞萌，想冲一下活动曲",
        importance=MemoryImportance.HIGH.value,
        context={"guild_id": 10, "channel_id": 20},
    )
    await manager.record_interaction(
        user_id=2,
        content="Bob: 我也在打舞萌",
        importance=MemoryImportance.HIGH.value,
        context={"guild_id": 10, "channel_id": 20},
    )

    memories = await recall.retrieve("舞萌活动怎么样", 1, 10, 20, limit=3)
    assert memories == ["Alice: 我最近在打舞萌，想冲一下活动曲"]

    other_user = await recall.retrieve("舞萌活动怎么样", 3, 10, 20, limit=3)
    assert other_user == []


async def test_memory_recall_channel_priority_and_privacy_filter():
    manager = MemoryManager()
    recall = MemoryRecallService(manager)

    await manager.record_interaction(
        user_id=1,
        content="Alice: 舞萌一般在隔壁频道聊",
        importance=MemoryImportance.MEDIUM.value,
        context={"guild_id": 10, "channel_id": 99},
    )
    await manager.record_interaction(
        user_id=1,
        content="Alice: 舞萌这边说的是活动组队",
        importance=MemoryImportance.MEDIUM.value,
        context={"guild_id": 10, "channel_id": 20},
    )
    await manager.record_interaction(
        user_id=1,
        content="Alice: 我的手机号是13800138000，舞萌账号也在里面",
        importance=MemoryImportance.CRITICAL.value,
        context={"guild_id": 10, "channel_id": 20},
    )

    memories = await recall.retrieve("舞萌活动", 1, 10, 20, limit=3)
    assert memories[0] == "Alice: 舞萌这边说的是活动组队"
    assert all("手机号" not in item for item in memories)


def test_fallback_planner_search_action():
    enabled = BrainPlanner(search_enabled=True)
    decision = enabled._fallback_decide(context_for("今天舞萌有活动吗"))
    assert decision.action == ActionType.SEARCH
    assert decision.tool_query == "今天舞萌有活动吗"

    disabled = BrainPlanner(search_enabled=False)
    disabled_decision = disabled._fallback_decide(context_for("今天舞萌有活动吗"))
    assert disabled_decision.action == ActionType.REPLY

    static_question = enabled._fallback_decide(context_for("舞萌怎么玩"))
    assert static_question.action == ActionType.REPLY

    personal_food = enabled._fallback_decide(context_for("我今天吃了这个，你觉得怎么样"))
    assert personal_food.action == ActionType.REPLY

    bot_food_joke = enabled._fallback_decide(context_for("今天我吃了菇菇"))
    assert bot_food_joke.action == ActionType.REPLY

    personal_followup = enabled._fallback_decide(context_for("你知道我吃了啥吗"))
    assert personal_followup.action == ActionType.REPLY

    group_arrangement = enabled._fallback_decide(context_for("晚上我们挑个时间玩"))
    assert group_arrangement.action != ActionType.SEARCH

    local_lore_question = enabled._fallback_decide(context_for("吃菇菇是什么"))
    assert local_lore_question.action == ActionType.REPLY

    cooldown_context = context_for("今天舞萌有活动吗")
    cooldown_context.bot_state.cooldown_count = 1
    cooldown_decision = enabled._fallback_decide(cooldown_context)
    assert cooldown_decision.action == ActionType.NO_REPLY

    focus_context = context_for("今天舞萌有活动吗")
    focus_context.bot_state.bot_focus_count = 3
    focus_decision = enabled._fallback_decide(focus_context)
    assert focus_decision.action == ActionType.NO_REPLY


class FakeLLM:
    api_key = "test"
    base_url = "test"

    async def chat(self, messages, **kwargs):
        return '{"action": "search", "reasoning": "需要最新信息", "tool_query": "舞萌 今天 活动"}'


async def test_llm_planner_search_parse():
    planner = BrainPlanner(llm_client=FakeLLM(), search_enabled=True)
    decision = await planner._llm_decide(context_for("今天舞萌有活动吗"))
    assert decision.action == ActionType.SEARCH
    assert decision.tool_query == "舞萌 今天 活动"

    false_positive = await planner._llm_decide(context_for("我今天吃了这个，你觉得怎么样"))
    assert false_positive.action == ActionType.REPLY

    disabled = BrainPlanner(llm_client=FakeLLM(), search_enabled=False)
    disabled_decision = await disabled._llm_decide(context_for("今天舞萌有活动吗"))
    assert disabled_decision.action == ActionType.REPLY


class FakeSearcher:
    calls = 0

    def __init__(self, learned=True):
        self.learned = learned

    async def learn_topic(self, topic: str, max_results: int = 5):
        FakeSearcher.calls += 1
        if not self.learned:
            return None
        return Knowledge(
            topic=topic,
            summary=f"{topic} 的临时搜索摘要",
            sources=["https://example.test/source"],
            raw_results=[],
        )


async def test_search_tool_success_failure_and_cache():
    FakeSearcher.calls = 0
    tool = SearchToolService(lambda guild_id: FakeSearcher(learned=True), cache_seconds=60)

    first = await tool.search_for_reply("舞萌活动", 10)
    second = await tool.search_for_reply("舞萌活动", 10)
    assert first.ok
    assert second.ok
    assert FakeSearcher.calls == 1
    assert "临时搜索摘要" in first.format_for_prompt()

    failed_tool = SearchToolService(lambda guild_id: FakeSearcher(learned=False), cache_seconds=0)
    failed = await failed_tool.search_for_reply("不存在的话题", 10)
    assert not failed.ok
    assert failed.summary == ""
    assert failed.failed_reason == "no_reliable_result"


def main():
    asyncio.run(test_memory_recall_current_user_only())
    asyncio.run(test_memory_recall_channel_priority_and_privacy_filter())
    test_fallback_planner_search_action()
    asyncio.run(test_llm_planner_search_parse())
    asyncio.run(test_search_tool_success_failure_and_cache())
    print("Memory recall/search tests passed")


if __name__ == "__main__":
    main()
