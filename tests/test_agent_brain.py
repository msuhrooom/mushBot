"""Tests for the Phase 1 shadow brain."""

import os
import sys
from datetime import datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import AgentBrain
from chat.agent.runtime import AgentContext, AgentInput
from chat.context.context_builder import BotState, ConversationContext, MessageContext
from services.llm_client import ToolCall, ToolChatResponse


class FakeToolLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def chat_with_tools(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return self.response


def agent_input(content="待会我要去超市") -> AgentInput:
    return AgentInput(
        guild_id=10,
        channel_id=20,
        user_id=30,
        bot_user_id=999,
        content=content,
        guild_name="Guild",
        channel_name="general",
        message_length=len(content),
    )


def agent_context(content="待会我要去超市") -> AgentContext:
    conversation = ConversationContext(
        recent_messages=[
            MessageContext(
                author_name="Alice",
                author_id=30,
                content=content,
                timestamp=datetime.now(),
            )
        ],
        bot_state=BotState(),
        guild_name="Guild",
        channel_name="general",
        bot_user_id=999,
    )
    return AgentContext(conversation=conversation)


@pytest.mark.asyncio
async def test_shadow_brain_converts_tool_calls_to_effects():
    response = ToolChatResponse(
        content="",
        tool_calls=[
            ToolCall(
                id="call_followup",
                name="schedule_followup",
                arguments={"note": "去超市", "delay_bucket": "in_2h"},
            ),
            ToolCall(
                id="call_reply",
                name="reply",
                arguments={"text": "超市加油菇"},
            ),
        ],
        message={"role": "assistant", "tool_calls": []},
    )
    llm = FakeToolLLM(response)
    brain = AgentBrain(llm)

    result = await brain.run_shadow(agent_input(), agent_context())

    assert result.status == "ok"
    assert result.primary_action == "reply"
    assert [effect.type for effect in result.effects] == ["schedule_followup", "reply"]
    assert result.effects[0].args == {"note": "去超市", "delay_bucket": "in_2h"}
    assert llm.calls[0][1]["tool_choice"] == "auto"
    tool_names = [tool["function"]["name"] for tool in llm.calls[0][1]["tools"]]
    assert "schedule_followup" in tool_names
    assert "stay_silent" in tool_names
