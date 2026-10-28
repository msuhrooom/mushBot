"""Admin-only debug commands for inspecting agent runtime traces."""

from __future__ import annotations

from io import BytesIO
import json
import os
from typing import Any

import discord
from discord.ext import commands

from chat.agent import AgentTraceReader
from config import Config
from services.app_services import AppServices


MAX_EMBED_FIELD = 900
MAX_PREVIEW = 180
MAX_LAST_LIMIT = 5


class AgentDebugCog(commands.Cog):
    """Discord command adapter for local agent trace inspection."""

    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices | None = None,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.reader = (
            services.agent_trace_reader
            if services
            else AgentTraceReader(os.path.join(cfg.data_dir, "agent_traces.jsonl"))
        )

    def _check_admin(self, ctx: commands.Context) -> bool:
        if self.cfg.admin_user_id and ctx.author.id == self.cfg.admin_user_id:
            return True
        return bool(ctx.guild and ctx.author.guild_permissions.administrator)

    async def _require_admin(self, ctx: commands.Context) -> bool:
        if self._check_admin(ctx):
            return True
        await ctx.send("权限不足：只有管理员可以查看 agent trace")
        return False

    @commands.command(name="agent_help")
    async def agent_help(self, ctx: commands.Context) -> None:
        """Show agent runtime and debug command help."""
        embed = discord.Embed(
            title="Agent Runtime 命令",
            description=(
                "菇菇现在的普通插话和非空 @ 回复会走 agent runtime："
                "observe -> assemble context -> plan -> execute -> trace。"
            ),
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="普通说明",
            value=(
                "runtime 会使用相关记忆、approved knowledge/lore 和 planner 决策。\n"
                "pending lore / pending knowledge 不会参与回复。"
            ),
            inline=False,
        )
        if self._check_admin(ctx):
            embed.add_field(
                name="管理员 debug",
                value=(
                    "`!agent_last [limit=1]` - 查看最近 trace 摘要\n"
                    "`!agent_trace <trace_id>` - 查看单条详细 trace\n"
                    "`!agent_seed <trace_id>` - 导出 replay seed"
                ),
                inline=False,
            )
            embed.set_footer(text="trace 里可能含聊天内容和 snippets，请只给管理员看")
        else:
            embed.add_field(
                name="权限",
                value="agent trace 只允许管理员查看。",
                inline=False,
            )
        await ctx.send(embed=embed)

    @commands.command(name="agent_last")
    async def agent_last(self, ctx: commands.Context, limit: int = 1) -> None:
        """Show recent agent traces as admin-safe summaries."""
        if not await self._require_admin(ctx):
            return

        traces = self.reader.recent(max(1, min(limit, MAX_LAST_LIMIT)))
        if not traces:
            await ctx.send("还没有 agent trace")
            return

        embed = discord.Embed(title="Agent Trace 最近记录", color=discord.Color.blurple())
        for trace in traces:
            embed.add_field(
                name=self._summary_title(trace),
                value=self._summary_value(trace),
                inline=False,
            )
        embed.set_footer(text="用 !agent_trace <trace_id> 查看详情")
        await ctx.send(embed=embed)

    @commands.command(name="agent_trace")
    async def agent_trace(self, ctx: commands.Context, trace_id: str) -> None:
        """Show one detailed trace."""
        if not await self._require_admin(ctx):
            return

        trace = self.reader.find_by_id(trace_id)
        if not trace:
            await ctx.send(f"没有找到 agent trace `{trace_id}`")
            return

        embed = self._detail_embed(trace)
        await ctx.send(embed=embed)

    @commands.command(name="agent_seed")
    async def agent_seed(self, ctx: commands.Context, trace_id: str) -> None:
        """Export a replay seed JSON for future eval/replay work."""
        if not await self._require_admin(ctx):
            return

        trace = self.reader.find_by_id(trace_id)
        if not trace:
            await ctx.send(f"没有找到 agent trace `{trace_id}`")
            return

        seed = self.reader.build_replay_seed(trace)
        content = json.dumps(seed, ensure_ascii=False, indent=2)
        if len(content) <= 1800:
            await ctx.send(f"```json\n{content}\n```")
            return

        filename = f"agent_seed_{seed.get('trace_id', 'unknown')[:8]}.json"
        await ctx.send(
            f"Replay seed `{seed.get('trace_id', '')}`",
            file=discord.File(BytesIO(content.encode("utf-8")), filename=filename),
        )

    def _summary_title(self, trace: dict[str, Any]) -> str:
        short_id = str(trace.get("trace_id", ""))[:8] or "unknown"
        created_at = str(trace.get("created_at", ""))[:19]
        trigger = trace.get("trigger_type", "ambient")
        return f"{short_id} · {trigger} · {created_at}"

    def _summary_value(self, trace: dict[str, Any]) -> str:
        input_data = trace.get("input") or {}
        decision = trace.get("decision") or {}
        search = trace.get("search") or {}
        outcome = trace.get("outcome") or {}
        memory_count = len(trace.get("memory_snippets") or [])
        knowledge_count = len(trace.get("knowledge_snippets") or [])
        lines = [
            f"input: {self._preview(input_data.get('content', ''))}",
            f"decision: {decision.get('action', '-')}"
            f" · {self._preview(decision.get('reasoning', ''), 120)}",
            f"context: memory={memory_count}, knowledge={knowledge_count}",
        ]
        if search:
            lines.append(
                f"search: ok={bool(search.get('ok'))}, query={self._preview(search.get('query', ''), 120)}"
            )
        lines.append(
            f"outcome: {outcome.get('kind', '-')}"
            f" · {self._preview(outcome.get('reply_text') or outcome.get('failure_reason') or '', 120)}"
        )
        return self._fit("\n".join(lines), MAX_EMBED_FIELD)

    def _detail_embed(self, trace: dict[str, Any]) -> discord.Embed:
        trace_id = str(trace.get("trace_id", ""))
        embed = discord.Embed(
            title=f"Agent Trace {trace_id[:8] or 'unknown'}",
            color=discord.Color.dark_teal(),
        )
        embed.add_field(name="ID", value=trace_id or "unknown", inline=False)
        embed.add_field(
            name="Input",
            value=self._format_dict(trace.get("input") or {}, keys=("content", "guild_id", "channel_id", "user_id")),
            inline=False,
        )
        embed.add_field(
            name="Context",
            value=self._format_context(trace.get("context_summary") or {}),
            inline=False,
        )
        embed.add_field(
            name="Decision",
            value=self._format_dict(trace.get("decision") or {}, keys=("action", "reasoning", "confidence", "tool_query")),
            inline=False,
        )
        search = trace.get("search") or {}
        if search:
            embed.add_field(
                name="Search",
                value=self._format_dict(search, keys=("query", "ok", "summary", "sources", "failed_reason")),
                inline=False,
            )
        embed.add_field(
            name="Snippets",
            value=self._format_snippets(trace),
            inline=False,
        )
        errors = trace.get("context_errors") or {}
        if errors:
            embed.add_field(
                name="Context Errors",
                value=self._format_dict(errors),
                inline=False,
            )
        embed.add_field(
            name="Outcome",
            value=self._format_dict(trace.get("outcome") or {}, keys=("kind", "should_send", "reply_text", "reaction", "failure_reason")),
            inline=False,
        )
        embed.set_footer(text="用 !agent_seed <trace_id> 导出 replay seed")
        return embed

    def _format_context(self, context: dict[str, Any]) -> str:
        bot_state = context.get("bot_state") or {}
        lines = [
            f"guild: {context.get('guild_name', '')}",
            f"channel: {context.get('channel_name', '')}",
            f"recent messages: {context.get('recent_message_count', 0)}",
            f"latest: {self._preview(context.get('latest_message', ''))}",
            f"bot_state: {self._preview(json.dumps(bot_state, ensure_ascii=False), 220)}",
        ]
        return self._fit("\n".join(lines), MAX_EMBED_FIELD)

    def _format_snippets(self, trace: dict[str, Any]) -> str:
        memory = trace.get("memory_snippets") or []
        knowledge = trace.get("knowledge_snippets") or []
        lines = [f"memory: {len(memory)}", f"knowledge: {len(knowledge)}"]
        for index, item in enumerate(memory[:3], start=1):
            lines.append(f"M{index}: {self._preview(item, 160)}")
        for index, item in enumerate(knowledge[:3], start=1):
            lines.append(f"K{index}: {self._preview(item, 160)}")
        return self._fit("\n".join(lines), MAX_EMBED_FIELD)

    def _format_dict(
        self,
        data: dict[str, Any],
        *,
        keys: tuple[str, ...] | None = None,
    ) -> str:
        keys = keys or tuple(data.keys())
        lines = []
        for key in keys:
            if key not in data:
                continue
            value = data[key]
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            lines.append(f"{key}: {self._preview(str(value), 220)}")
        return self._fit("\n".join(lines) or "-", MAX_EMBED_FIELD)

    @staticmethod
    def _preview(value: Any, limit: int = MAX_PREVIEW) -> str:
        text = str(value or "").replace("\n", " ").strip()
        if len(text) <= limit:
            return text or "-"
        return text[: limit - 1] + "…"

    @staticmethod
    def _fit(value: str, limit: int) -> str:
        if len(value) <= limit:
            return value or "-"
        return value[: limit - 1] + "…"
