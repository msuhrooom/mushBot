"""Tests for agent trace reader and debug commands."""

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from chat.agent import AgentTraceReader
from config import Config

agent_debug_path = os.path.join(ROOT, "src", "cogs", "agent_debug.py")
agent_debug_spec = importlib.util.spec_from_file_location(
    "agent_debug_test_module",
    agent_debug_path,
)
agent_debug_module = importlib.util.module_from_spec(agent_debug_spec)
assert agent_debug_spec and agent_debug_spec.loader
agent_debug_spec.loader.exec_module(agent_debug_module)
AgentDebugCog = agent_debug_module.AgentDebugCog


def trace(trace_id, content, *, action="reply", outcome="reply", long=False):
    long_text = "x" * 4000 if long else content
    return {
        "trace_id": trace_id,
        "created_at": "2026-06-08T12:00:00Z",
        "trigger_type": "mention",
        "input": {
            "guild_id": 10,
            "channel_id": 20,
            "user_id": 30,
            "content": long_text,
            "is_mentioned": True,
        },
        "context_summary": {
            "guild_name": "Guild",
            "channel_name": "general",
            "recent_message_count": 2,
            "latest_message": content,
            "bot_state": {"mood": "neutral", "cooldown_count": 0},
        },
        "memory_snippets": ["Alice said she likes maimai"],
        "knowledge_snippets": ["maimai: arcade rhythm game"],
        "context_errors": {"memory": "memory down"} if trace_id == "trace2" else {},
        "decision": {
            "action": action,
            "reasoning": "被 @ 了，必须回复",
            "confidence": 1.0,
            "tool_query": "maimai event" if action == "search" else "",
        },
        "search": {
            "query": "maimai event",
            "ok": True,
            "summary": "event summary",
            "sources": ["https://example.test"],
            "failed_reason": "",
        }
        if action == "search"
        else {},
        "outcome": {
            "kind": outcome,
            "should_send": outcome != "failed",
            "reply_text": long_text,
            "reaction": "",
            "failure_reason": "runtime failed" if outcome == "failed" else "",
        },
    }


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            if isinstance(row, str):
                handle.write(row + "\n")
            else:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class FakeCtx:
    def __init__(self, *, admin=True):
        self.guild = SimpleNamespace(id=10, name="Guild")
        self.author = SimpleNamespace(
            id=99 if admin else 123,
            guild_permissions=SimpleNamespace(administrator=admin),
        )
        self.sent = []

    async def send(self, content=None, *, embed=None, file=None):
        self.sent.append({"content": content, "embed": embed, "file": file})


def build_cog(reader, *, admin_user_id=0):
    cfg = Config(token="test", prefix="!", default_lang="en", admin_user_id=admin_user_id)
    services = SimpleNamespace(agent_trace_reader=reader)
    return AgentDebugCog(bot=None, cfg=cfg, services=services)


def test_trace_reader_recent_find_and_seed():
    missing = AgentTraceReader("/tmp/does-not-exist-agent-trace.jsonl")
    assert missing.recent() == []

    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "agent_traces.jsonl")
        write_jsonl(
            path,
            [
                trace("trace1", "old"),
                "{bad json",
                trace("trace2", "new", action="search"),
            ],
        )
        reader = AgentTraceReader(path)
        recent = reader.recent(2)
        assert [item["trace_id"] for item in recent] == ["trace2", "trace1"]
        assert reader.find_by_id("trace2")["input"]["content"] == "new"
        assert reader.find_by_id("trace")["trace_id"] == "trace2"
        assert reader.find_by_id("missing") is None

        seed = reader.build_replay_seed(recent[0])
        assert seed["input"]["content"] == "new"
        assert seed["bot_state"]["mood"] == "neutral"
        assert seed["expected_decision"]["action"] == "search"
        assert seed["expected_outcome"]["kind"] == "reply"


async def test_agent_debug_commands_permissions_and_outputs():
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "agent_traces.jsonl")
        write_jsonl(
            path,
            [
                trace("trace1", "old"),
                trace("trace2", "new", action="search"),
            ],
        )
        cog = build_cog(AgentTraceReader(path))

        non_admin = FakeCtx(admin=False)
        await cog.agent_last.callback(cog, non_admin)
        assert non_admin.sent[0]["content"] == "权限不足：只有管理员可以查看 agent trace"

        non_admin_help = FakeCtx(admin=False)
        await cog.agent_help.callback(cog, non_admin_help)
        help_fields = {field.name: field.value for field in non_admin_help.sent[-1]["embed"].fields}
        assert "普通说明" in help_fields
        assert "权限" in help_fields
        assert "!agent_trace" not in "\n".join(help_fields.values())

        admin = FakeCtx(admin=True)
        await cog.agent_last.callback(cog, admin, 2)
        embed = admin.sent[-1]["embed"]
        assert embed.title == "Agent Trace 最近记录"
        assert len(embed.fields) == 2
        assert "memory=1" in embed.fields[0].value
        assert "Alice said" not in embed.fields[0].value

        admin_help = FakeCtx(admin=True)
        await cog.agent_help.callback(cog, admin_help)
        admin_help_fields = {
            field.name: field.value for field in admin_help.sent[-1]["embed"].fields
        }
        assert "管理员 debug" in admin_help_fields
        assert "!agent_trace" in admin_help_fields["管理员 debug"]

        detail = FakeCtx(admin=True)
        await cog.agent_trace.callback(cog, detail, "trace2")
        detail_embed = detail.sent[-1]["embed"]
        field_names = [field.name for field in detail_embed.fields]
        assert "Snippets" in field_names
        assert "Context Errors" in field_names

        missing = FakeCtx(admin=True)
        await cog.agent_trace.callback(cog, missing, "missing")
        assert missing.sent[-1]["content"] == "没有找到 agent trace `missing`"

        seed = FakeCtx(admin=True)
        await cog.agent_seed.callback(cog, seed, "trace2")
        assert seed.sent[-1]["content"].startswith("```json")
        assert "expected_decision" in seed.sent[-1]["content"]


async def test_agent_seed_uses_file_for_large_payload():
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "agent_traces.jsonl")
        write_jsonl(path, [trace("trace-long", "large", long=True)])
        cog = build_cog(AgentTraceReader(path))
        ctx = FakeCtx(admin=True)
        await cog.agent_seed.callback(cog, ctx, "trace-long")
        assert ctx.sent[-1]["file"] is not None
        assert ctx.sent[-1]["content"].startswith("Replay seed")


def main():
    test_trace_reader_recent_find_and_seed()
    asyncio.run(test_agent_debug_commands_permissions_and_outputs())
    asyncio.run(test_agent_seed_uses_file_for_large_payload())
    print("Agent trace debug tests passed")


if __name__ == "__main__":
    main()
