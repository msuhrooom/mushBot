"""Tool abstractions for the agent brain.

This module is intentionally behavior-neutral: it only defines the registry
and message shapes needed by the future tool-calling brain. Existing runtime
paths do not import or execute these tools yet.
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from typing import Any, Callable, Iterable


ToolHandler = Callable[[dict[str, Any], Any], Any]


@dataclass(frozen=True)
class ToolResult:
    """Structured result returned by a tool execution."""

    content: str = ""
    data: dict[str, Any] | None = None
    is_error: bool = False

    def as_tool_message(self, tool_call_id: str) -> dict[str, Any]:
        """Convert this result into an OpenAI-compatible tool message."""
        return {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "content": self._message_content(),
        }

    def _message_content(self) -> str:
        if self.data is None and not self.is_error:
            return self.content

        payload: dict[str, Any] = {"content": self.content}
        if self.data is not None:
            payload["data"] = self.data
        if self.is_error:
            payload["is_error"] = True
        return json.dumps(payload, ensure_ascii=False)


@dataclass(frozen=True)
class Tool:
    """A callable tool exposed to the future brain loop."""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Tool name is required")
        if not self.description:
            raise ValueError("Tool description is required")
        if self.parameters.get("type") != "object":
            raise ValueError("Tool parameters must be a JSON schema object")

    def schema(self) -> dict[str, Any]:
        """Return the OpenAI-compatible function tool schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    async def execute(self, args: dict[str, Any], ctx: Any = None) -> ToolResult:
        """Execute the tool handler and normalize its return value."""
        result = self.handler(args, ctx)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, ToolResult):
            raise TypeError(f"Tool {self.name} returned {type(result).__name__}, expected ToolResult")
        return result


class ToolRegistry:
    """Small registry for agent tools."""

    def __init__(self, tools: Iterable[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or ():
            self.register(tool)

    def register(self, tool: Tool) -> "ToolRegistry":
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool registered: {tool.name}")
        self._tools[tool.name] = tool
        return self

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"Unknown tool: {name}") from exc

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    async def execute(self, name: str, args: dict[str, Any], ctx: Any = None) -> ToolResult:
        return await self.get(name).execute(args, ctx)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
