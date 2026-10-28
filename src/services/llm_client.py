"""Shared LLM client for DeepSeek-compatible chat completions."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Iterable

import httpx

logger = logging.getLogger("llm_client")


@dataclass(frozen=True)
class ToolCall:
    """A parsed function tool call returned by the chat-completions API."""

    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""


@dataclass(frozen=True)
class ToolChatResponse:
    """Assistant response that may contain tool calls."""

    content: str
    tool_calls: list[ToolCall]
    message: dict[str, Any]

    @property
    def needs_tool_execution(self) -> bool:
        return bool(self.tool_calls)


class LLMClient:
    """Small wrapper around the DeepSeek chat-completions API."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        default_model: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY")
        self.base_url = base_url or os.getenv(
            "DEEPSEEK_BASE_URL",
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.default_model = default_model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

        if not self.api_key:
            logger.warning("DEEPSEEK_API_KEY not set; LLM calls will fail or use caller fallback")

    @property
    def is_available(self) -> bool:
        return bool(self.api_key)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 150,
        timeout: float = 30.0,
    ) -> str:
        """Call the chat API asynchronously and return assistant text."""
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")

        data = self._build_payload(messages, model, temperature, max_tokens)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(self.base_url, headers=self._headers(), json=data)
            response.raise_for_status()
            result = response.json()
        return result["choices"][0]["message"]["content"]

    def chat_sync(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 150,
        timeout: float = 30.0,
    ) -> str:
        """Synchronous compatibility call for older code paths."""
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")

        data = self._build_payload(messages, model, temperature, max_tokens)
        with httpx.Client(timeout=timeout) as client:
            response = client.post(self.base_url, headers=self._headers(), json=data)
            response.raise_for_status()
            result = response.json()
        return result["choices"][0]["message"]["content"]

    async def json_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        schema_name: str = "json",
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 300,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Call the model and parse the first JSON object from the response."""
        content = await self.chat(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
        )
        try:
            return self.extract_json(content)
        except Exception as exc:
            logger.error("Failed to parse %s response as JSON: %s", schema_name, exc)
            raise ValueError(f"Invalid {schema_name} JSON response") from exc

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Iterable[dict[str, Any]],
        tool_choice: str | dict[str, Any] | None = "auto",
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 300,
        timeout: float = 30.0,
    ) -> ToolChatResponse:
        """Call the chat API with function tools and parse returned tool calls.

        This performs exactly one model request. The future brain loop will call
        this repeatedly, execute any returned tools, append ``role: tool``
        messages, and then call back into this method for the next step.
        """
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")

        data = self._build_payload(
            messages,
            model,
            temperature,
            max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(self.base_url, headers=self._headers(), json=data)
            response.raise_for_status()
            result = response.json()

        message = result["choices"][0]["message"]
        return self._parse_tool_chat_message(message)

    @staticmethod
    def extract_json(content: str) -> dict[str, Any]:
        """Extract a JSON object from plain or fenced model output."""
        output = content.strip()
        if "```json" in output:
            output = output.split("```json", 1)[1].split("```", 1)[0].strip()
        elif "```" in output:
            output = output.split("```", 1)[1].split("```", 1)[0].strip()
        else:
            start = output.find("{")
            end = output.rfind("}") + 1
            if start >= 0 and end > start:
                output = output[start:end]
        parsed = json.loads(output)
        if not isinstance(parsed, dict):
            raise ValueError("JSON response is not an object")
        return parsed

    def _build_payload(
        self,
        messages: Iterable[dict[str, Any]],
        model: str | None,
        temperature: float,
        max_tokens: int,
        *,
        tools: Iterable[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "model": model or self.default_model,
            "messages": list(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools is not None:
            payload["tools"] = list(tools)
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        return payload

    @classmethod
    def _parse_tool_chat_message(cls, message: dict[str, Any]) -> ToolChatResponse:
        content = message.get("content") or ""
        raw_calls = message.get("tool_calls") or []
        tool_calls = [cls._parse_tool_call(raw_call) for raw_call in raw_calls]
        return ToolChatResponse(content=content, tool_calls=tool_calls, message=message)

    @staticmethod
    def _parse_tool_call(raw_call: dict[str, Any]) -> ToolCall:
        call_type = raw_call.get("type", "function")
        if call_type != "function":
            raise ValueError(f"Unsupported tool call type: {call_type}")

        function = raw_call.get("function") or {}
        call_id = raw_call.get("id") or ""
        name = function.get("name") or ""
        raw_arguments = function.get("arguments") or "{}"

        if not call_id:
            raise ValueError("Tool call is missing id")
        if not name:
            raise ValueError("Tool call is missing function name")

        try:
            arguments = json.loads(raw_arguments)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON arguments for tool {name}") from exc
        if not isinstance(arguments, dict):
            raise ValueError(f"Tool {name} arguments must be a JSON object")

        return ToolCall(
            id=call_id,
            name=name,
            arguments=arguments,
            raw_arguments=raw_arguments,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
