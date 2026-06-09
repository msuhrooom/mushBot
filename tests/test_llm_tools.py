"""Tests for Phase 0 tool-calling primitives."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import Tool, ToolRegistry, ToolResult
from services import llm_client as llm_client_module
from services.llm_client import LLMClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def fake_async_client(response_payload, captured_requests):
    class FakeAsyncClient:
        def __init__(self, timeout):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def post(self, url, *, headers=None, json=None):
            captured_requests.append(
                {
                    "url": url,
                    "headers": headers,
                    "json": json,
                    "timeout": self.timeout,
                }
            )
            return FakeResponse(response_payload)

    return FakeAsyncClient


@pytest.mark.asyncio
async def test_tool_registry_schema_execution_and_result_message():
    async def handler(args, ctx):
        return ToolResult(
            content=f"{ctx['prefix']}: {args['text']}",
            data={"length": len(args["text"])},
        )

    tool = Tool(
        name="reply",
        description="Prepare a chat reply.",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        handler=handler,
    )
    registry = ToolRegistry([tool])

    assert len(registry) == 1
    assert registry.schemas() == [
        {
            "type": "function",
            "function": {
                "name": "reply",
                "description": "Prepare a chat reply.",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
        }
    ]

    result = await registry.execute("reply", {"text": "hello"}, {"prefix": "ok"})
    message = result.as_tool_message("call_123")

    assert message["role"] == "tool"
    assert message["tool_call_id"] == "call_123"
    content = json.loads(message["content"])
    assert content == {"content": "ok: hello", "data": {"length": 5}}


def test_tool_registry_rejects_duplicate_names():
    def handler(args, ctx):
        return ToolResult(content="ok")

    tool = Tool(
        name="reply",
        description="Prepare a chat reply.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
    )
    registry = ToolRegistry([tool])

    with pytest.raises(ValueError, match="Duplicate tool"):
        registry.register(tool)


@pytest.mark.asyncio
async def test_chat_with_tools_posts_schema_and_parses_tool_calls(monkeypatch):
    response_payload = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_abc",
                            "type": "function",
                            "function": {
                                "name": "reply",
                                "arguments": '{"text": "行吧"}',
                            },
                        }
                    ],
                }
            }
        ]
    }
    captured = []
    monkeypatch.setattr(
        llm_client_module.httpx,
        "AsyncClient",
        fake_async_client(response_payload, captured),
    )

    client = LLMClient(
        api_key="test-key",
        base_url="https://example.test/chat",
        default_model="test-model",
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "reply",
                "description": "Prepare a chat reply.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]

    result = await client.chat_with_tools(
        [{"role": "user", "content": "hi"}],
        tools=tools,
        tool_choice="auto",
        temperature=0.1,
        max_tokens=64,
        timeout=7.0,
    )

    assert captured[0]["url"] == "https://example.test/chat"
    assert captured[0]["headers"]["Authorization"] == "Bearer test-key"
    assert captured[0]["timeout"] == 7.0
    assert captured[0]["json"]["model"] == "test-model"
    assert captured[0]["json"]["tools"] == tools
    assert captured[0]["json"]["tool_choice"] == "auto"
    assert result.needs_tool_execution is True
    assert result.content == ""
    assert result.tool_calls[0].id == "call_abc"
    assert result.tool_calls[0].name == "reply"
    assert result.tool_calls[0].arguments == {"text": "行吧"}


@pytest.mark.asyncio
async def test_chat_with_tools_accepts_tool_result_messages(monkeypatch):
    response_payload = {
        "choices": [{"message": {"role": "assistant", "content": "done"}}],
    }
    captured = []
    monkeypatch.setattr(
        llm_client_module.httpx,
        "AsyncClient",
        fake_async_client(response_payload, captured),
    )

    client = LLMClient(api_key="test-key")
    tool_message = ToolResult(content="search result").as_tool_message("call_search")

    result = await client.chat_with_tools(
        [
            {"role": "assistant", "content": "", "tool_calls": []},
            tool_message,
        ],
        tools=[],
    )

    assert captured[0]["json"]["messages"][1] == tool_message
    assert result.needs_tool_execution is False
    assert result.content == "done"


def test_tool_call_parser_rejects_invalid_arguments():
    with pytest.raises(ValueError, match="Invalid JSON arguments"):
        LLMClient._parse_tool_chat_message(
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_bad",
                        "type": "function",
                        "function": {
                            "name": "reply",
                            "arguments": "not json",
                        },
                    }
                ],
            }
        )
