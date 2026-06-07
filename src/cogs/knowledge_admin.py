"""Knowledge v2 management commands for the Discord bot."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
import json
import logging
from typing import Optional

import discord
from discord.ext import commands

from config import Config
from services.app_services import AppServices
from services.mongodb_manager import get_mongodb_manager
from services.knowledge_v2 import (
    CandidateStatus,
    KnowledgeCandidateRepository,
    KnowledgeCandidateService,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgeEntryRepository,
    KnowledgeService,
)

logger = logging.getLogger("knowledge_admin")

class KnowledgeAdminCog(commands.Cog):
    """Knowledge v2 command adapter.

    Legacy command names are preserved, but all reads/writes use v2
    ``knowledge_entries`` and ``knowledge_candidates`` collections.
    """

    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices | None = None,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.services = services

        if services:
            self.entry_repo = services.knowledge_entries
            self.candidate_repo = services.knowledge_candidates
            self.knowledge_service = services.knowledge_service
            self.candidate_service = services.knowledge_candidate_service
        else:
            mongo = get_mongodb_manager()
            self.entry_repo = KnowledgeEntryRepository(mongo)
            self.candidate_repo = KnowledgeCandidateRepository(mongo)
            self.knowledge_service = KnowledgeService(self.entry_repo)
            self.candidate_service = KnowledgeCandidateService(
                self.candidate_repo,
                self.knowledge_service,
            )

    def _check_admin(self, user_id: int) -> bool:
        return bool(self.cfg.admin_user_id) and user_id == self.cfg.admin_user_id

    def _check_server_admin(self, ctx: commands.Context) -> bool:
        if self._check_admin(ctx.author.id):
            return True
        return bool(ctx.guild and ctx.author.guild_permissions.administrator)

    @staticmethod
    def _guild_id(ctx: commands.Context) -> Optional[int]:
        return ctx.guild.id if ctx.guild else None

    async def _require_server_admin(self, ctx: commands.Context) -> bool:
        if not self._check_server_admin(ctx):
            await ctx.send("权限不足：只有服务器管理员可以管理知识库")
            return False
        return True

    # ===== Approved knowledge commands =====

    @commands.command(name="kb_add_game")
    async def add_game_knowledge(
        self,
        ctx: commands.Context,
        keyword: str,
        topic: str,
        knowledge: str,
        game_type: str,
    ) -> None:
        """Add approved game knowledge.

        Usage: !kb_add_game <keyword> <topic> <knowledge> <game_type>
        """
        if not await self._require_server_admin(ctx):
            return

        entry = await self.knowledge_service.add_manual_entry(
            keyword=keyword,
            content=knowledge,
            domain=KnowledgeDomain.GAME.value,
            category=game_type,
            guild_id=self._guild_id(ctx),
            created_by=ctx.author.id,
            aliases=[topic] if topic.lower() != keyword.lower() else [],
            source_type=f"manual_add_by_{ctx.author.id}",
        )
        await ctx.send(embed=self._entry_embed("游戏知识已添加", entry))

    @commands.command(name="kb_search_game")
    async def search_game_knowledge(
        self,
        ctx: commands.Context,
        query: str,
        game_type: Optional[str] = None,
    ) -> None:
        """Search approved game knowledge."""
        entries = await self.knowledge_service.search_entries(
            query,
            self._guild_id(ctx),
            domain=KnowledgeDomain.GAME.value,
            category=game_type,
            limit=10,
        )
        await self._send_entries(ctx, entries, f"游戏知识搜索：{query}")

    @commands.command(name="kb_delete_game")
    async def delete_game_knowledge(self, ctx: commands.Context, keyword: str) -> None:
        """Delete a guild-scoped game entry by keyword."""
        if not await self._require_server_admin(ctx):
            return

        deleted = await self.entry_repo.delete_by_keyword(
            keyword,
            self._guild_id(ctx),
            domain=KnowledgeDomain.GAME.value,
        )
        if deleted:
            await ctx.send(f"已删除 `{keyword}` 的游戏知识")
        else:
            await ctx.send(f"没有找到本服务器的 `{keyword}` 游戏知识")

    @commands.command(name="kb_add_slang")
    async def add_slang(self, ctx: commands.Context, keyword: str, *, meaning: str) -> None:
        """Add approved slang knowledge."""
        if not await self._require_server_admin(ctx):
            return

        entry = await self.knowledge_service.add_manual_entry(
            keyword=keyword,
            content=meaning,
            domain=KnowledgeDomain.SLANG.value,
            category="slang",
            guild_id=self._guild_id(ctx),
            created_by=ctx.author.id,
            source_type=f"manual_add_by_{ctx.author.id}",
        )
        await ctx.send(embed=self._entry_embed("黑话已添加", entry))

    @commands.command(name="kb_search_slang")
    async def search_slang(self, ctx: commands.Context, *, query: str) -> None:
        """Search approved slang knowledge."""
        entries = await self.knowledge_service.search_entries(
            query,
            self._guild_id(ctx),
            domain=KnowledgeDomain.SLANG.value,
            limit=10,
        )
        await self._send_entries(ctx, entries, f"黑话搜索：{query}")

    @commands.command(name="kb_delete_slang")
    async def delete_slang(self, ctx: commands.Context, *, keyword: str) -> None:
        """Delete a guild-scoped slang entry by keyword."""
        if not await self._require_server_admin(ctx):
            return

        deleted = await self.entry_repo.delete_by_keyword(
            keyword,
            self._guild_id(ctx),
            domain=KnowledgeDomain.SLANG.value,
        )
        if deleted:
            await ctx.send(f"已删除 `{keyword}` 的黑话")
        else:
            await ctx.send(f"没有找到本服务器的 `{keyword}` 黑话")

    # ===== Candidate review commands =====

    @commands.command(name="kb_candidates")
    async def list_candidates(
        self,
        ctx: commands.Context,
        mode: str = "pending",
        limit: int = 10,
    ) -> None:
        """List knowledge candidates.

        Usage: !kb_candidates [all|pending] [limit]
        """
        status = CandidateStatus.PENDING.value
        title = "待审核知识候选"
        if mode.isdigit():
            limit = int(mode)
            mode = "pending"
        elif mode.lower() == "all":
            status = None
            title = "知识候选审核记录"
        elif mode.lower() != "pending":
            await ctx.send("用法：`!kb_candidates [pending|all] [limit]`")
            return

        candidates = await self.candidate_repo.list_by_status(
            self._guild_id(ctx),
            status,
            limit=max(1, min(limit, 25)),
        )
        if not candidates:
            await ctx.send("暂无候选")
            return

        embed = discord.Embed(title=title, color=discord.Color.gold())
        for candidate in candidates:
            embed.add_field(
                name=f"{candidate.candidate_id} · {candidate.keyword} · {candidate.status}",
                value=(
                    f"{candidate.proposed_domain}/{candidate.proposed_category}\n"
                    f"risk={candidate.risk_level}, action={candidate.auto_action}, "
                    f"confidence={candidate.confidence:.2f}\n"
                    f"{candidate.summary[:160]}{'...' if len(candidate.summary) > 160 else ''}"
                ),
                inline=False,
            )
        await ctx.send(embed=embed)

    @commands.command(name="kb_candidate")
    async def show_candidate(self, ctx: commands.Context, candidate_id: str) -> None:
        """Show a knowledge candidate."""
        candidate = await self.candidate_repo.find_by_id(candidate_id)
        if not candidate:
            await ctx.send(f"没有找到候选 `{candidate_id}`")
            return
        await ctx.send(embed=self._candidate_embed(candidate))

    @commands.command(name="kb_approve")
    async def approve_candidate(self, ctx: commands.Context, candidate_id: str) -> None:
        """Approve a pending candidate into approved knowledge."""
        if not await self._require_server_admin(ctx):
            return

        entry = await self.candidate_service.approve(candidate_id, ctx.author.id)
        if not entry:
            await ctx.send(f"候选 `{candidate_id}` 不存在或已经审核过")
            return
        await ctx.send(embed=self._entry_embed("候选已批准", entry))

    @commands.command(name="kb_reject")
    async def reject_candidate(
        self,
        ctx: commands.Context,
        candidate_id: str,
        *,
        reason: str = "未说明原因",
    ) -> None:
        """Reject a pending candidate."""
        if not await self._require_server_admin(ctx):
            return

        success = await self.candidate_service.reject(candidate_id, ctx.author.id, reason)
        if success:
            await ctx.send(f"已拒绝候选 `{candidate_id}`")
        else:
            await ctx.send(f"候选 `{candidate_id}` 不存在或已经审核过")

    # ===== Stats and maintenance =====

    @commands.command(name="kb_stats")
    async def knowledge_stats(self, ctx: commands.Context) -> None:
        """Show Knowledge v2 statistics."""
        guild_id = self._guild_id(ctx)
        stats = await self.knowledge_service.stats(guild_id)
        candidate_counts = await self.candidate_repo.count_by_status(guild_id)
        source_counts = await self.entry_repo.count_by_source_type(guild_id)

        domain_lines = "\n".join(
            f"{domain}: {count}" for domain, count in stats["by_domain"].items()
        )
        candidate_lines = "\n".join(
            f"{status}: {count}" for status, count in candidate_counts.items()
        )
        auto_approved = source_counts.get("auto_approved", 0)
        pending = candidate_counts.get(CandidateStatus.PENDING.value, 0)
        rejected = candidate_counts.get(CandidateStatus.REJECTED.value, 0)

        embed = discord.Embed(title="Knowledge v2 统计", color=discord.Color.blue())
        embed.add_field(
            name="健康指标",
            value=(
                f"approved entries: {stats['total']}\n"
                f"pending candidates: {pending}\n"
                f"rejected candidates: {rejected}\n"
                f"auto-approved entries: {auto_approved}"
            ),
            inline=False,
        )
        embed.add_field(name="已批准知识分类", value=domain_lines or "0", inline=False)
        embed.add_field(name="候选状态", value=candidate_lines or "0", inline=False)
        embed.add_field(
            name="自动学习",
            value=(
                f"auto-approved: {auto_approved}\n"
                f"pending: {pending}\n"
                f"如 pending 快速增长，先关闭 AUTO_CANDIDATE_LEARNING"
            ),
            inline=False,
        )
        if stats["game_categories"]:
            games = "\n".join(
                f"{name}: {count}" for name, count in sorted(stats["game_categories"].items())
            )
            embed.add_field(name="游戏分类", value=games, inline=False)
        embed.set_footer(text="旧 game_knowledge/internet_slang 集合未计入")
        await ctx.send(embed=embed)

    @commands.command(name="kb_list_games")
    async def list_game_types(self, ctx: commands.Context) -> None:
        """List game categories in approved v2 knowledge."""
        categories = await self.knowledge_service.list_game_categories(self._guild_id(ctx))
        if not categories:
            await ctx.send("Knowledge v2 里还没有游戏分类")
            return
        await ctx.send("游戏分类：\n" + "\n".join(f"- {category}" for category in categories))

    @commands.command(name="kb_export_game")
    async def export_game_knowledge(self, ctx: commands.Context, *, game_type: str) -> None:
        """Export approved v2 game knowledge for a category."""
        if not await self._require_server_admin(ctx):
            return

        entries = [
            entry
            for entry in await self.entry_repo.visible_entries(self._guild_id(ctx))
            if entry.domain == KnowledgeDomain.GAME.value
            and entry.category.lower() == game_type.lower()
        ]
        if not entries:
            await ctx.send(f"没有找到 `{game_type}` 的 v2 游戏知识")
            return

        export_data = [
            {
                "entry_id": entry.entry_id,
                "keyword": entry.keyword,
                "aliases": entry.aliases,
                "category": entry.category,
                "content": entry.content,
                "sources": entry.sources,
                "source_type": entry.source_type,
            }
            for entry in entries
        ]
        content = json.dumps(export_data, ensure_ascii=False, indent=2)
        filename = f"knowledge_v2_{game_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        await ctx.send(
            f"导出成功，共 {len(entries)} 条",
            file=discord.File(BytesIO(content.encode("utf-8")), filename=filename),
        )

    @commands.command(name="kb_clear_game")
    async def clear_game_knowledge(
        self,
        ctx: commands.Context,
        game_type: str,
        confirm: str,
    ) -> None:
        """Clear approved v2 game knowledge for a category in this guild."""
        if not await self._require_server_admin(ctx):
            return
        if confirm.lower() != game_type.lower():
            await ctx.send(f"确认失败，请输入 `{game_type}` 作为确认参数")
            return

        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("此命令只能在服务器中使用")
            return
        deleted = await self.entry_repo.delete_category(
            guild_id,
            KnowledgeDomain.GAME.value,
            game_type,
        )
        await ctx.send(f"已删除 `{game_type}` 的 v2 游戏知识 {deleted} 条")

    @commands.command(name="kb_clean_null")
    async def clean_null_game_types(self, ctx: commands.Context) -> None:
        """Compatibility no-op for old schema cleanup."""
        if not await self._require_server_admin(ctx):
            return
        await ctx.send("Knowledge v2 不使用旧的 null game_type 清理流程，无需操作")

    @commands.command(name="kb_make_global")
    async def make_knowledge_global(
        self,
        ctx: commands.Context,
        knowledge_type: str,
        keyword: str,
    ) -> None:
        """Make a guild-scoped v2 entry global."""
        if not self._check_admin(ctx.author.id):
            await ctx.send("权限不足：只有 Supreme 管理员可以设置全局知识")
            return

        domain = {
            "game": KnowledgeDomain.GAME.value,
            "slang": KnowledgeDomain.SLANG.value,
            "general": KnowledgeDomain.GENERAL.value,
        }.get(knowledge_type)
        if not domain:
            await ctx.send("知识类型必须是 game、slang 或 general")
            return

        success = await self.entry_repo.make_global(keyword, self._guild_id(ctx), domain)
        if success:
            await ctx.send(f"`{keyword}` 已设为全局 v2 知识")
        else:
            await ctx.send(f"没有找到本服务器的 `{keyword}` v2 知识")

    @commands.command(name="kb_clear_server")
    async def clear_server_knowledge(self, ctx: commands.Context, confirm: str) -> None:
        """Clear this guild's v2 entries and candidates only."""
        if not await self._require_server_admin(ctx):
            return

        guild_id = self._guild_id(ctx)
        if guild_id is None or not ctx.guild:
            await ctx.send("此命令只能在服务器中使用")
            return

        server_name = ctx.guild.name
        if confirm.upper() != "CONFIRM" and confirm.lower() not in server_name.lower():
            await ctx.send(
                f"此命令只会删除 **{server_name}** 的 Knowledge v2 条目和候选，"
                f"不会删除用户记忆或旧集合。\n确认请使用 `!kb_clear_server CONFIRM`"
            )
            return

        entry_deleted = await self.entry_repo.delete_guild(guild_id)
        candidate_deleted = await self.candidate_repo.delete_guild(guild_id)
        await ctx.send(
            f"Knowledge v2 已清空：批准知识 {entry_deleted} 条，候选 {candidate_deleted} 条。"
        )
        logger.warning(
            "User %s cleared Knowledge v2 for guild %s: %s entries, %s candidates",
            ctx.author.id,
            guild_id,
            entry_deleted,
            candidate_deleted,
        )

    @commands.command(name="kb_server_info")
    async def server_info(self, ctx: commands.Context) -> None:
        """Show current server and Knowledge v2 stats."""
        if not ctx.guild:
            await ctx.send("此命令只能在服务器中使用")
            return

        stats = await self.knowledge_service.stats(ctx.guild.id)
        candidate_counts = await self.candidate_repo.count_by_status(ctx.guild.id)
        embed = discord.Embed(
            title="服务器信息",
            description=f"服务器名称：{ctx.guild.name}",
            color=discord.Color.blue(),
        )
        embed.add_field(name="服务器ID", value=str(ctx.guild.id), inline=False)
        embed.add_field(name="Knowledge v2 条目", value=str(stats["total"]), inline=True)
        embed.add_field(
            name="待审核候选",
            value=str(candidate_counts.get(CandidateStatus.PENDING.value, 0)),
            inline=True,
        )
        embed.set_footer(text="用户记忆和旧知识集合不属于 Knowledge v2 统计")
        await ctx.send(embed=embed)

    @commands.command(name="kb_help")
    async def knowledge_help(self, ctx: commands.Context) -> None:
        """Show Knowledge v2 command help."""
        is_admin = self._check_server_admin(ctx)
        embed = discord.Embed(
            title="Knowledge v2 命令",
            description="旧命令名保留，但底层使用新的 v2 知识系统",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="查询",
            value=(
                "`!knowledge <keyword>`\n"
                "`!kb_search_game <query> [game_type]`\n"
                "`!kb_search_slang <query>`\n"
                "`!kb_list_games`\n"
                "`!kb_stats`"
            ),
            inline=False,
        )
        embed.add_field(
            name="候选",
            value=(
                "`!learn <topic>` - 创建候选\n"
                "`!kb_candidates [pending|all] [limit]`\n"
                "`!kb_candidate <candidate_id>`"
            ),
            inline=False,
        )
        if is_admin:
            embed.add_field(
                name="管理",
                value=(
                    "`!kb_add_game <keyword> <topic> <knowledge> <game_type>`\n"
                    "`!kb_add_slang <keyword> <meaning>`\n"
                    "`!kb_approve <candidate_id>`\n"
                    "`!kb_reject <candidate_id> <reason>`\n"
                    "`!kb_delete_game <keyword>`\n"
                    "`!kb_delete_slang <keyword>`\n"
                    "`!kb_clear_server CONFIRM`"
                ),
                inline=False,
            )
        embed.set_footer(text="旧集合未迁移、未读取、未删除")
        await ctx.send(embed=embed)

    async def _send_entries(
        self,
        ctx: commands.Context,
        entries: list[KnowledgeEntry],
        title: str,
    ) -> None:
        if not entries:
            await ctx.send("没有找到相关 v2 知识")
            return

        embed = discord.Embed(title=title, color=discord.Color.green())
        for entry in entries[:10]:
            embed.add_field(
                name=f"{entry.keyword} · {entry.domain}/{entry.category}",
                value=entry.content[:300] + ("..." if len(entry.content) > 300 else ""),
                inline=False,
            )
        await ctx.send(embed=embed)

    @staticmethod
    def _entry_embed(title: str, entry: KnowledgeEntry) -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.green())
        embed.add_field(name="ID", value=entry.entry_id, inline=False)
        embed.add_field(name="关键词", value=entry.keyword, inline=True)
        embed.add_field(name="分类", value=f"{entry.domain}/{entry.category}", inline=True)
        embed.add_field(name="范围", value=entry.scope, inline=True)
        if entry.aliases:
            embed.add_field(name="别名", value=", ".join(entry.aliases), inline=False)
        embed.add_field(name="内容", value=entry.content[:500], inline=False)
        return embed

    @staticmethod
    def _candidate_embed(candidate) -> discord.Embed:
        color = discord.Color.gold()
        if candidate.status == CandidateStatus.APPROVED.value:
            color = discord.Color.green()
        elif candidate.status == CandidateStatus.REJECTED.value:
            color = discord.Color.red()

        embed = discord.Embed(
            title=f"候选 {candidate.candidate_id}",
            color=color,
        )
        risk_value = (
            f"risk: {candidate.risk_level}\n"
            f"action: {candidate.auto_action}\n"
            f"confidence: {candidate.confidence:.2f}"
        )
        embed.add_field(name="状态", value=candidate.status, inline=True)
        embed.add_field(name="风险评估", value=risk_value, inline=True)
        embed.add_field(name="关键词", value=candidate.keyword, inline=True)
        embed.add_field(
            name="分类",
            value=f"{candidate.proposed_domain}/{candidate.proposed_category}",
            inline=True,
        )
        embed.add_field(name="摘要", value=candidate.summary[:800], inline=False)
        if candidate.risk_reasons:
            embed.add_field(
                name="风险原因",
                value=", ".join(candidate.risk_reasons[:8]),
                inline=False,
            )
        if candidate.trusted_sources:
            embed.add_field(
                name="可信来源命中",
                value="\n".join(candidate.trusted_sources[:5]),
                inline=False,
            )
        if candidate.privacy_flags:
            embed.add_field(
                name="隐私标记",
                value=", ".join(candidate.privacy_flags[:8]),
                inline=False,
            )
        if candidate.assessed_at:
            embed.add_field(name="评估时间", value=str(candidate.assessed_at), inline=False)
        if candidate.sources:
            embed.add_field(name="来源", value="\n".join(candidate.sources[:5]), inline=False)
        if candidate.rejection_reason:
            embed.add_field(name="拒绝原因", value=candidate.rejection_reason, inline=False)
        return embed


async def setup(bot: commands.Bot, cfg: Config) -> None:
    cog = KnowledgeAdminCog(bot, cfg)
    await bot.add_cog(cog)
