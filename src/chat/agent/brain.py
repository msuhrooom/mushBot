"""Shadow brain for the tool-calling agent migration.

Phase 1 runs this brain alongside the legacy runtime. It only predicts effects
and never executes side-effect tools or sends Discord messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

from services.llm_client import LLMClient, ToolChatResponse
from .tools import Tool, ToolRegistry, ToolResult


@dataclass(frozen=True)
class BrainEffect:
    """A predicted action/tool call from the shadow brain."""

    type: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrainResult:
    """The shadow brain's prediction for one message."""

    effects: list[BrainEffect] = field(default_factory=list)
    content: str = ""
    status: str = "ok"
    error: str = ""
    latency_ms: int = 0
    raw_message: dict[str, Any] = field(default_factory=dict)

    @property
    def primary_action(self) -> str:
        if self.status != "ok":
            return "error"
        if not self.effects:
            return "no_reply"

        effect_types = [effect.type for effect in self.effects]
        for action in ("reply", "react", "search"):
            if action in effect_types:
                return action
        if effect_types == ["stay_silent"]:
            return "no_reply"
        return "tool_only"


class AgentBrain:
    """Tool-calling brain used for Phase 1 shadow comparisons."""

    def __init__(
        self,
        llm_client: LLMClient,
        *,
        registry: ToolRegistry | None = None,
        model: str | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.registry = registry or build_shadow_tool_registry()
        self.model = model

    async def run_shadow(self, agent_input: Any, agent_context: Any) -> BrainResult:
        """Predict effects for a message without executing any effects."""
        started = time.monotonic()
        try:
            response = await self.llm_client.chat_with_tools(
                self._build_messages(agent_input, agent_context),
                tools=self.registry.schemas(),
                tool_choice="auto",
                model=self.model,
                temperature=0.3,
                max_tokens=300,
                timeout=20.0,
            )
            return self._to_result(response, started)
        except Exception as exc:
            return BrainResult(
                status="error",
                error=str(exc),
                latency_ms=self._latency_ms(started),
            )

    def _build_messages(self, agent_input: Any, agent_context: Any) -> list[dict[str, Any]]:
        conversation = getattr(agent_context, "conversation", None)
        if conversation is not None:
            context_text = conversation.format_for_prompt(max_messages=10)
        else:
            context_text = ""

        trigger = "mention" if getattr(agent_input, "is_mentioned", False) else "ambient"
        content = getattr(agent_input, "content", "")

        user_prompt = (
            f"触发类型: {trigger}\n"
            f"最新消息: {content}\n\n"
            f"{context_text}\n"
            "请只通过工具表达你会做什么。可以组合多个工具，例如 schedule_followup + reply。"
        )
        return [
            {"role": "system", "content": SHADOW_BRAIN_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

    def _to_result(self, response: ToolChatResponse, started: float) -> BrainResult:
        effects = [
            BrainEffect(type=call.name, args=call.arguments)
            for call in response.tool_calls
        ]
        if not effects and response.content.strip():
            effects = [BrainEffect(type="reply", args={"text": response.content.strip()})]
        return BrainResult(
            effects=effects,
            content=response.content,
            latency_ms=self._latency_ms(started),
            raw_message=response.message,
        )

    @staticmethod
    def _latency_ms(started: float) -> int:
        return int((time.monotonic() - started) * 1000)


def _noop_tool_result(args: dict[str, Any], ctx: Any) -> ToolResult:
    return ToolResult(content="shadow only", data={"args": args})


def build_shadow_tool_registry() -> ToolRegistry:
    """Build the first shadow tool set. Handlers are never executed in Phase 1."""
    return ToolRegistry(
        [
            Tool(
                name="reply",
                description="Predict sending one short chat reply as 菇菇.",
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "The exact short reply text.",
                        }
                    },
                    "required": ["text"],
                },
                handler=_noop_tool_result,
            ),
            Tool(
                name="react",
                description="Predict adding one emoji reaction instead of sending text.",
                parameters={
                    "type": "object",
                    "properties": {
                        "emoji": {
                            "type": "string",
                            "description": "A single emoji reaction.",
                        }
                    },
                    "required": ["emoji"],
                },
                handler=_noop_tool_result,
            ),
            Tool(
                name="search",
                description="Predict that current/latest external facts should be searched before replying.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query.",
                        }
                    },
                    "required": ["query"],
                },
                handler=_noop_tool_result,
            ),
            Tool(
                name="schedule_followup",
                description="Predict scheduling a future follow-up/reminder for the user's plan.",
                parameters={
                    "type": "object",
                    "properties": {
                        "note": {"type": "string", "description": "What to follow up on."},
                        "delay_bucket": {
                            "type": "string",
                            "description": "Coarse timing such as in_2h, tonight, tomorrow, next_week.",
                        },
                        "immediate_ack": {
                            "type": "string",
                            "description": "Optional short encouragement to send now.",
                        },
                    },
                    "required": ["note", "delay_bucket"],
                },
                handler=_noop_tool_result,
            ),
            Tool(
                name="remember",
                description="Predict that this message contains durable knowledge or memory worth keeping.",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "description": "memory, lore, knowledge, or preference."},
                        "summary": {"type": "string", "description": "Short thing to remember."},
                    },
                    "required": ["kind", "summary"],
                },
                handler=_noop_tool_result,
            ),
            Tool(
                name="stay_silent",
                description="Predict doing nothing for this message.",
                parameters={
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string", "description": "Short reason for silence."}
                    },
                    "required": ["reason"],
                },
                handler=_noop_tool_result,
            ),
        ]
    )


SHADOW_BRAIN_SYSTEM_PROMPT = """你是菇菇的下一代 tool-calling 大脑，正在影子模式里观察旧管道。

目标：
- 只预测你会做哪些事，不真的执行。
- 像群友一样短、自然、少说。
- 可以组合工具，例如 schedule_followup + reply。
- 如果不该插话，调用 stay_silent。

工具选择规则：
- reply：确实应该发一句文字时使用，text 要短。
- react：只需要轻轻回应时使用。
- search：问题明显需要最新外部事实时使用。
- schedule_followup：用户提到将来的计划、考试、出门、活动、待办，适合之后回访。
- remember：消息里有稳定偏好、群内 lore、知识点时使用。
- stay_silent：大多数普通闲聊、冷却、没必要插话时使用。

你在 shadow mode，不要解释，不要输出分析。"""
