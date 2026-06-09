"""Discord commands for guild-local lore."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord.ext import commands

from config import Config
from services.app_services import AppServices
from services.knowledge_v2 import (
    CandidateStatus,
    KnowledgeCandidateRepository,
    KnowledgeCandidateService,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgeEntryRepository,
    KnowledgeService,
)
from services.lore_service import (
    APPROVED_LORE_SOURCE,
    LORE_CATEGORY,
    LoreScanMessage,
    LoreService,
)


# ---------------------------------------------------------------------------
# 交互式审核 UI 组件（View + Modal）
# ---------------------------------------------------------------------------

def _extract_prefill_meaning(candidate) -> str:
    """从候选摘要中提取自动检测到的含义，用于 Modal 预填充。

    优先使用 LLM 识别的含义（由 _llm_verify_candidates 写入），
    其次使用规则提取的定义（由 _find_definitions_in_messages 写入）。
    """
    summary = getattr(candidate, "summary", "") or ""
    # "[LLM 识别含义] xxx\n\n..." 格式
    m = re.search(r"\[LLM 识别含义\]\s*(.+?)(?:\n\n|\Z)", summary, re.DOTALL)
    if m:
        return m.group(1).strip()[:400]
    # "**检测到可能的含义**：xxx" 格式
    m = re.search(r"\*\*检测到可能的含义\*\*：(.+?)(?:\n|\Z)", summary)
    if m:
        return m.group(1).strip()[:400]
    return ""


def _build_review_embed(
    candidate,
    *,
    index: int,
    total: int,
    approved: int,
    rejected: int,
) -> discord.Embed:
    """构建单个候选词的审核 Embed。"""
    prefill = _extract_prefill_meaning(candidate)
    reasons = candidate.risk_reasons or []
    freq  = next((r.replace("repeated_", "").replace("_messages", "") for r in reasons if r.startswith("repeated_")), "?")
    users = next((r.replace("used_by_",  "").replace("_users",    "") for r in reasons if r.startswith("used_by_")),  "?")

    embed = discord.Embed(
        title=f"🔍 Lore 候选审核  {index} / {total}",
        description=f"## {candidate.keyword}",
        color=discord.Color.gold(),
    )
    embed.add_field(name="出现次数", value=freq,  inline=True)
    embed.add_field(name="不同用户", value=users, inline=True)
    embed.add_field(name="置信度",   value=f"{int(candidate.confidence * 100)}%", inline=True)

    # 上下文示例
    if candidate.origin_message:
        lines = [ln.strip() for ln in candidate.origin_message.strip().splitlines() if ln.strip()]
        preview = "\n".join(f"• {ln[:80]}" for ln in lines[:3])
        embed.add_field(name="上下文示例", value=preview or "（无示例）", inline=False)

    # 自动检测含义（供参考，Modal 里可修改）
    if prefill:
        embed.add_field(name="🤖 自动检测含义（可修改）", value=prefill, inline=False)

    embed.set_footer(text=f"已批准 {approved}  已跳过 {rejected}  ·  5 分钟无操作自动超时")
    return embed


class LoreApproveMeaningModal(discord.ui.Modal):
    """填写 lore 含义的弹出表单；点击「批准」按钮时触发。

    注：此版本的 discord.py 要求在 __init__ 里构造 InputText 并以
    positional arg 传给 super().__init__()，不支持 class-level 属性方式。
    Modal 回调方法为 callback()，不是 on_submit()。
    """

    def __init__(
        self,
        *,
        keyword: str,
        default_meaning: str,
        review_view: "LoreCandidateReviewView",
        candidate,
    ) -> None:
        # InputText 的 value 参数用于预填充（用户看到的初始文本）
        self._meaning_input = discord.ui.InputText(
            label="这个词在本群的意思",
            style=discord.InputTextStyle.paragraph,
            placeholder="描述这个词/梗的含义（留空则使用自动检测结果）",
            required=False,
            max_length=500,
            value=default_meaning[:500] if default_meaning else "",
        )
        self._default_meaning = default_meaning
        self._review_view = review_view
        self._candidate = candidate
        super().__init__(self._meaning_input, title=f"批准 · {keyword[:40]}", timeout=300)

    async def callback(self, interaction: discord.Interaction) -> None:
        # 用户提交的值；留空时退回到自动检测结果
        submitted = (self._meaning_input.value or "").strip()
        final_meaning = submitted or self._default_meaning
        await interaction.response.defer()
        await self._review_view._do_approve(self._candidate, final_meaning)


class LoreCandidateReviewView(discord.ui.View):
    """Lore 候选逐条交互审核 View。"""

    def __init__(
        self,
        *,
        candidates: list,
        lore_service,
        candidate_service,
        guild_id: int,
        requester_id: int,
    ) -> None:
        super().__init__(timeout=300)
        self._all: list       = list(candidates)
        self._remaining: list = list(candidates)
        self._lore_service    = lore_service
        self._candidate_service = candidate_service
        self._guild_id        = guild_id
        self._requester_id    = requester_id
        self.approved: list[str] = []
        self.rejected: list[str] = []
        self.message: Optional[discord.Message] = None

    # ---- 权限检查：只有发起审核的管理员可操作 ----

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self._requester_id:
            await interaction.response.send_message(
                "只有发起审核的管理员才能操作这个审核流程。",
                ephemeral=True,
            )
            return False
        return True

    # ---- 按钮 ----

    # 注：此 discord.py 分支（pycord）的 button callback 签名为 (self, button, interaction)，
    # 与官方 discord.py 的 (self, interaction, button) 相反。
    # 原因见 view.py:621：item.callback = partial(func, self, item)，
    # 调用时 item.callback(interaction) → func(self, item, interaction)。

    @discord.ui.button(label="✅ 批准", style=discord.ButtonStyle.success, row=0)
    async def approve_button(
        self, button: discord.ui.Button, interaction: discord.Interaction
    ) -> None:
        if not self._remaining:
            await interaction.response.defer()
            return
        candidate = self._remaining[0]
        default_meaning = _extract_prefill_meaning(candidate)
        modal = LoreApproveMeaningModal(
            keyword=candidate.keyword,
            default_meaning=default_meaning,
            review_view=self,
            candidate=candidate,
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="❌ 跳过", style=discord.ButtonStyle.danger, row=0)
    async def reject_button(
        self, button: discord.ui.Button, interaction: discord.Interaction
    ) -> None:
        if not self._remaining:
            await interaction.response.defer()
            return
        candidate = self._remaining.pop(0)
        self.rejected.append(candidate.keyword)
        try:
            await self._candidate_service.reject(
                candidate.candidate_id, self._requester_id, "manual_review_skip"
            )
        except Exception:
            pass
        await interaction.response.defer()
        await self._advance()

    @discord.ui.button(label="⏹ 结束审核", style=discord.ButtonStyle.secondary, row=0)
    async def stop_button(
        self, button: discord.ui.Button, interaction: discord.Interaction
    ) -> None:
        await interaction.response.defer()
        self._remaining.clear()
        await self._show_done()

    # ---- 内部逻辑 ----

    async def _do_approve(self, candidate, meaning: str) -> None:
        """Modal 提交后调用：更新含义并批准候选。"""
        # 从队列移除（按 ID，防止重复处理）
        self._remaining = [c for c in self._remaining if c.candidate_id != candidate.candidate_id]

        if meaning:
            candidate.summary = meaning
            try:
                await self._lore_service.candidates.update(candidate)
            except Exception:
                pass

        try:
            await self._candidate_service.approve(
                candidate.candidate_id,
                self._requester_id,
                source_type=APPROVED_LORE_SOURCE,
            )
        except Exception:
            pass
        self.approved.append(candidate.keyword)
        await self._advance()

    async def _advance(self) -> None:
        """推进到下一个候选；队列为空时显示完成汇总。"""
        if not self._remaining:
            await self._show_done()
            return
        next_c = self._remaining[0]
        index  = len(self._all) - len(self._remaining) + 1
        embed  = _build_review_embed(
            next_c,
            index=index,
            total=len(self._all),
            approved=len(self.approved),
            rejected=len(self.rejected),
        )
        if self.message:
            await self.message.edit(embed=embed, view=self)

    async def _show_done(self) -> None:
        """审核全部完成，显示结果汇总并移除按钮。"""
        self.clear_items()
        embed = discord.Embed(title="审核完成", color=discord.Color.green())
        embed.add_field(
            name=f"✅ 批准 {len(self.approved)} 条",
            value="、".join(self.approved) or "无",
            inline=False,
        )
        embed.add_field(
            name=f"❌ 跳过 {len(self.rejected)} 条",
            value="、".join(self.rejected) or "无",
            inline=False,
        )
        if self._remaining:
            embed.add_field(
                name=f"⏭ 未审核 {len(self._remaining)} 条",
                value="、".join(c.keyword for c in self._remaining),
                inline=False,
            )
        if self.message:
            await self.message.edit(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self.clear_items()
        if self.message:
            try:
                embed = discord.Embed(
                    title="⏰ 审核超时",
                    description="5 分钟无操作，审核会话已结束。可重新运行 `!lore_review`。",
                    color=discord.Color.red(),
                )
                await self.message.edit(embed=embed, view=self)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class LoreCog(commands.Cog):
    """Guild lore commands backed by Knowledge v2."""

    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        *,
        services: AppServices | None = None,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        if services:
            self.lore_service = services.lore_service
            self.knowledge_service = services.knowledge_service
            self.candidate_repo = services.knowledge_candidates
            self.candidate_service = services.knowledge_candidate_service
            return

        entry_repo = KnowledgeEntryRepository()
        candidate_repo = KnowledgeCandidateRepository()
        knowledge_service = KnowledgeService(entry_repo)
        self.lore_service = LoreService(
            entry_repository=entry_repo,
            candidate_repository=candidate_repo,
            knowledge_service=knowledge_service,
        )
        self.knowledge_service = knowledge_service
        self.candidate_repo = candidate_repo
        self.candidate_service = KnowledgeCandidateService(candidate_repo, knowledge_service)

    @commands.command(name="lore")
    async def lore(self, ctx: commands.Context, *, keyword: str) -> None:
        """Search approved lore in the current server."""
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        entries = await self.lore_service.search_lore(keyword, guild_id, limit=5)
        if not entries:
            await ctx.send(f"还没有找到 `{keyword}` 的本群 lore")
            return
        await ctx.send(embed=self._entries_embed(f"本群 lore：{keyword}", entries))

    @commands.command(name="lore_suggest")
    async def lore_suggest(self, ctx: commands.Context, *, payload: str) -> None:
        """Create a pending lore candidate.

        Usage: !lore_suggest <keyword> | <解释>
        """
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        parsed = self._parse_pipe_payload(payload)
        if not parsed:
            await ctx.send("用法：`!lore_suggest <keyword> | <解释>`")
            return
        keyword, content = parsed

        candidate = await self.lore_service.suggest_lore(
            keyword,
            content,
            guild_id,
            ctx.author.id,
            origin_message=payload,
        )
        if not candidate:
            await ctx.send(f"`{keyword}` 已经是本群 approved lore，不会重复创建候选")
            return
        await ctx.send(
            f"已提交 lore 候选 `{candidate.keyword}`，"
            f"等管理员用 `!lore_approve {candidate.candidate_id}` 确认。"
        )

    @commands.command(name="lore_add")
    async def lore_add(self, ctx: commands.Context, *, payload: str) -> None:
        """Add approved lore directly. Admin only.

        Usage: !lore_add <keyword> | <解释>
        """
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        parsed = self._parse_pipe_payload(payload)
        if not parsed:
            await ctx.send("用法：`!lore_add <keyword> | <解释>`")
            return
        keyword, content = parsed

        existing = await self.lore_service.find_existing_lore(keyword, [], guild_id)
        if existing:
            await ctx.send(embed=self._entry_embed("Lore 已存在", existing))
            return

        entry = await self.lore_service.add_lore(
            keyword,
            content,
            guild_id,
            ctx.author.id,
            source_message=self._message_source(ctx),
        )
        await ctx.send(embed=self._entry_embed("Lore 已添加", entry))

    @commands.command(name="lore_alias")
    async def lore_alias(self, ctx: commands.Context, *, payload: str) -> None:
        """Add aliases to an approved lore entry. Admin only.

        Usage: !lore_alias <keyword> | <alias1,alias2>
        """
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        parsed = self._parse_pipe_payload(payload)
        if not parsed:
            await ctx.send("用法：`!lore_alias <keyword> | <alias1,alias2>`")
            return
        keyword, alias_text = parsed
        aliases = [part.strip() for part in alias_text.split(",") if part.strip()]
        if not aliases:
            await ctx.send("至少提供一个 alias")
            return

        target = await self.lore_service.find_lore(keyword, guild_id)
        if not target:
            await ctx.send(f"没有找到 `{keyword}` 的本群 lore")
            return
        conflict = await self.lore_service.find_existing_lore(
            "",
            aliases,
            guild_id,
            exclude_entry_id=target.entry_id,
        )
        if conflict:
            await ctx.send(f"alias 已被 `{conflict.keyword}` 使用，未更新")
            return

        entry = await self.lore_service.add_aliases(keyword, aliases, guild_id)
        if not entry:
            await ctx.send(f"没有更新 `{keyword}` 的 alias")
            return
        await ctx.send(embed=self._entry_embed("Lore alias 已更新", entry))

    @commands.command(name="lore_delete")
    async def lore_delete(self, ctx: commands.Context, *, keyword: str) -> None:
        """Delete approved guild lore. Admin only."""
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        if await self.lore_service.delete_lore(keyword, guild_id):
            await ctx.send(f"已删除 `{keyword}` 的本群 lore")
        else:
            await ctx.send(f"没有找到 `{keyword}` 的本群 lore")

    @commands.command(name="lore_candidates")
    async def lore_candidates(self, ctx: commands.Context, limit: int = 10) -> None:
        """List pending lore candidates. Admin only."""
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        candidates = await self.lore_service.list_lore_candidates(
            guild_id,
            status=CandidateStatus.PENDING.value,
            limit=max(1, min(limit, 25)),
        )
        if not candidates:
            await ctx.send("暂无待审核 lore")
            return
        embed = discord.Embed(title="待审核 lore", color=discord.Color.gold())
        for candidate in candidates:
            embed.add_field(
                name=f"{candidate.candidate_id} · {candidate.keyword}",
                value=(
                    f"risk={candidate.risk_level}, confidence={candidate.confidence:.2f}\n"
                    f"{candidate.summary[:220]}{'...' if len(candidate.summary) > 220 else ''}"
                ),
                inline=False,
            )
        await ctx.send(embed=embed)

    @commands.command(name="lore_review")
    async def lore_review(self, ctx: commands.Context, limit: int = 10) -> None:
        """Interactive lore candidate review session. Admin only.

        Usage: !lore_review [limit=10]

        逐条弹出 pending lore 候选，每条可点击「批准」填写正式含义，或「跳过」拒绝。
        批准时含义字段会自动预填 LLM/规则检测到的解读，可直接修改或留空保留自动内容。
        """
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return

        candidates = await self.lore_service.list_lore_candidates(
            guild_id,
            status=CandidateStatus.PENDING.value,
            limit=max(1, min(limit, 25)),
        )
        if not candidates:
            await ctx.send(
                "暂无待审核 lore 候选。可先运行 `!lore_scan` 或 `!lore_scan --llm` 生成候选。"
            )
            return

        view = LoreCandidateReviewView(
            candidates=candidates,
            lore_service=self.lore_service,
            candidate_service=self.candidate_service,
            guild_id=guild_id,
            requester_id=ctx.author.id,
        )
        embed = _build_review_embed(
            candidates[0],
            index=1,
            total=len(candidates),
            approved=0,
            rejected=0,
        )
        msg = await ctx.send(embed=embed, view=view)
        view.message = msg

    @commands.command(name="lore_clear_candidates")
    async def lore_clear_candidates(
        self,
        ctx: commands.Context,
        confirm: str = "",
    ) -> None:
        """Clear pending lore candidates for the current guild. Admin only."""
        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None:
            await ctx.send("lore 只能在服务器里用")
            return
        if confirm.upper() != "CONFIRM":
            await ctx.send(
                "此命令只会清空当前服务器的 pending lore candidates，"
                "不会删除 approved lore 或审核历史。\n"
                "确认请使用：`!lore_clear_candidates CONFIRM`"
            )
            return

        deleted = await self.lore_service.clear_pending_lore_candidates(guild_id)
        await ctx.send(f"已清空 pending lore candidates：{deleted} 条")

    @commands.command(name="lore_scan")
    async def lore_scan(
        self,
        ctx: commands.Context,
        days: int = 7,
        limit: int = 1000,
        *,
        flags: str = "",
    ) -> None:
        """Scan server channel history and create pending lore candidates. Admin only.

        Usage: !lore_scan [days=7] [per_channel_limit=1000] [--llm]

        --llm  扫描后对 top 候选额外做一次 LLM 语义验证（更准确，慢约 5 秒）
        """
        use_llm = "llm" in flags.lower()

        if not await self._require_admin(ctx):
            return
        guild_id = self._guild_id(ctx)
        if guild_id is None or not ctx.guild:
            await ctx.send("lore 只能在服务器里用")
            return
        channels = self._scan_channels(ctx)
        if not channels:
            await ctx.send("没有可扫描的文字频道")
            return

        guild_me = getattr(ctx.guild, "me", None)
        days = max(1, min(days, 30))
        limit = max(50, min(limit, 1000))
        after = datetime.now(timezone.utc) - timedelta(days=days)

        messages: list[LoreScanMessage] = []
        scanned_channels = 0
        skipped_channels = 0
        async with ctx.typing():
            for channel in channels:
                if not hasattr(channel, "history"):
                    skipped_channels += 1
                    continue
                permissions = (
                    channel.permissions_for(guild_me)
                    if guild_me and hasattr(channel, "permissions_for")
                    else None
                )
                if permissions and (
                    not getattr(permissions, "read_message_history", True)
                    or not getattr(permissions, "view_channel", True)
                ):
                    skipped_channels += 1
                    continue
                scanned_channels += 1
                async for message in channel.history(after=after, limit=limit, oldest_first=False):
                    if getattr(message.author, "bot", False):
                        continue
                    content = (getattr(message, "content", "") or "").strip()
                    if not content or content.startswith(self.cfg.prefix):
                        continue
                    messages.append(
                        LoreScanMessage(
                            content=content,
                            author_id=getattr(message.author, "id", None),
                            message_id=getattr(message, "id", None),
                            channel_id=getattr(message.channel, "id", getattr(channel, "id", None)),
                            created_at=getattr(message, "created_at", None),
                        )
                    )

            result = await self.lore_service.scan_messages_for_lore_candidates(
                messages,
                guild_id,
                ctx.author.id,
                min_count=self.cfg.lore_min_repeat_count,
                min_users=self.cfg.lore_min_users,
                max_candidates=10,
                llm_verify=use_llm,
            )

        if not result.created_candidates:
            await ctx.send(
                "扫描完成，没有生成新的 lore 候选。\n"
                f"扫描频道 {scanned_channels} 个，跳过频道 {skipped_channels} 个。\n"
                f"扫描消息 {result.scanned_messages} 条，可分析消息 {result.considered_messages} 条，"
                f"候选短语 {result.candidate_terms} 个。"
            )
            return

        if use_llm:
            llm_note = f"（LLM 验证通过 {result.llm_verified} 条，过滤 {len(result.llm_filtered)} 条）"
        else:
            llm_note = ""
        embed = discord.Embed(
            title="Lore 扫描完成",
            description=(
                f"扫描最近 {days} 天全服务器可读文字频道，"
                f"生成 {len(result.created_candidates)} 条 pending lore{llm_note}。"
            ),
            color=discord.Color.gold(),
        )
        llm_stats = ""
        if use_llm:
            llm_stats = (
                f"\nLLM 验证通过: {result.llm_verified}"
                f"\nLLM 过滤掉: {len(result.llm_filtered)}"
            )
            if result.llm_filtered:
                filtered_preview = "、".join(result.llm_filtered[:6])
                if len(result.llm_filtered) > 6:
                    filtered_preview += f" 等{len(result.llm_filtered)}个"
                llm_stats += f"\n  └ {filtered_preview}"
        embed.add_field(
            name="扫描统计",
            value=(
                f"扫描频道: {scanned_channels}\n"
                f"跳过频道: {skipped_channels}\n"
                f"每频道最多消息: {limit}\n"
                f"扫描消息: {result.scanned_messages}\n"
                f"可分析消息: {result.considered_messages}\n"
                f"候选短语: {result.candidate_terms}\n"
                f"跳过已存在: {len(result.skipped_existing)}\n"
                f"跳过待审核: {len(result.skipped_pending)}"
                + llm_stats
            ),
            inline=False,
        )
        for candidate in result.created_candidates[:10]:
            embed.add_field(
                name=f"{candidate.candidate_id} · {candidate.keyword}",
                value=(
                    f"confidence={candidate.confidence:.2f}\n"
                    f"{candidate.summary[:180]}{'...' if len(candidate.summary) > 180 else ''}"
                ),
                inline=False,
            )
        embed.set_footer(text="建议使用 !lore_review 开启交互式审核，也可用 !lore_approve <id> | <解释> 逐条批准")
        await ctx.send(embed=embed)

    @commands.command(name="lore_approve")
    async def lore_approve(
        self,
        ctx: commands.Context,
        candidate_id: str,
        *,
        content: str = "",
    ) -> None:
        """Approve a pending lore candidate. Admin only."""
        if not await self._require_admin(ctx):
            return
        candidate = await self.candidate_repo.find_by_id(candidate_id)
        if not self._is_reviewable_lore_candidate(candidate, self._guild_id(ctx)):
            await ctx.send(f"候选 `{candidate_id}` 不存在、不是 lore，或已经审核过")
            return

        approved_content = self._strip_optional_pipe(content)
        if approved_content:
            candidate.summary = approved_content
            await self.candidate_repo.update(candidate)

        entry = await self.candidate_service.approve(
            candidate_id,
            ctx.author.id,
            source_type=APPROVED_LORE_SOURCE,
        )
        if not entry:
            await ctx.send(f"候选 `{candidate_id}` 不存在或已经审核过")
            return
        await ctx.send(embed=self._entry_embed("Lore 候选已批准", entry))

    @commands.command(name="lore_reject")
    async def lore_reject(
        self,
        ctx: commands.Context,
        candidate_id: str,
        *,
        reason: str = "未说明原因",
    ) -> None:
        """Reject a pending lore candidate. Admin only."""
        if not await self._require_admin(ctx):
            return
        candidate = await self.candidate_repo.find_by_id(candidate_id)
        if not self._is_reviewable_lore_candidate(candidate, self._guild_id(ctx)):
            await ctx.send(f"候选 `{candidate_id}` 不存在、不是 lore，或已经审核过")
            return

        success = await self.candidate_service.reject(candidate_id, ctx.author.id, reason)
        if success:
            await ctx.send(f"已拒绝 lore 候选 `{candidate_id}`")
        else:
            await ctx.send(f"候选 `{candidate_id}` 不存在或已经审核过")

    @commands.command(name="lore_help")
    async def lore_help(self, ctx: commands.Context) -> None:
        """Show lore command help."""
        embed = discord.Embed(
            title="Lore 命令",
            description="本群 lore 是服务器内的梗、称呼和约定，会进入 Knowledge v2。",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="普通用户",
            value=(
                "`!lore <keyword>`\n"
                "`!lore_suggest <keyword> | <解释>`"
            ),
            inline=False,
        )
        if self._check_admin(ctx):
            embed.add_field(
                name="管理员",
                value=(
                    "`!lore_add <keyword> | <解释>`\n"
                    "`!lore_alias <keyword> | <alias1,alias2>`\n"
                    "`!lore_delete <keyword>`\n"
                    "`!lore_candidates [limit]`\n"
                    "`!lore_clear_candidates CONFIRM`\n"
                    "`!lore_scan [days=7] [per_channel_limit=1000] [--llm]`\n"
                    "`!lore_review [limit=10]` — 交互式逐条审核\n"
                    "`!lore_approve <candidate_id> [| 正式解释]`\n"
                    "`!lore_reject <candidate_id> <reason>`"
                ),
                inline=False,
            )
        await ctx.send(embed=embed)

    @staticmethod
    def _parse_pipe_payload(payload: str) -> Optional[tuple[str, str]]:
        if "|" not in payload:
            return None
        keyword, content = payload.split("|", 1)
        keyword = keyword.strip()
        content = content.strip()
        if not keyword or not content:
            return None
        return keyword, content

    @staticmethod
    def _strip_optional_pipe(content: str) -> str:
        text = content.strip()
        if text.startswith("|"):
            text = text[1:].strip()
        return text

    @staticmethod
    def _guild_id(ctx: commands.Context) -> Optional[int]:
        return ctx.guild.id if ctx.guild else None

    @staticmethod
    def _scan_channels(ctx: commands.Context) -> list:
        channels = list(getattr(ctx.guild, "text_channels", []) or [])
        if channels:
            return channels
        return [ctx.channel] if getattr(ctx, "channel", None) is not None else []

    def _check_admin(self, ctx: commands.Context) -> bool:
        if self.cfg.admin_user_id and ctx.author.id == self.cfg.admin_user_id:
            return True
        permissions = getattr(ctx.author, "guild_permissions", None)
        return bool(permissions and getattr(permissions, "administrator", False))

    async def _require_admin(self, ctx: commands.Context) -> bool:
        if self._check_admin(ctx):
            return True
        await ctx.send("权限不足：只有管理员可以管理本群 lore")
        return False

    @staticmethod
    def _is_reviewable_lore_candidate(candidate, guild_id: Optional[int]) -> bool:
        return bool(
            guild_id is not None
            and candidate
            and candidate.guild_id == guild_id
            and candidate.status == CandidateStatus.PENDING.value
            and candidate.proposed_domain == KnowledgeDomain.GENERAL.value
            and candidate.proposed_category.lower() == LORE_CATEGORY
        )

    @staticmethod
    def _message_source(ctx: commands.Context) -> Optional[str]:
        guild = getattr(ctx, "guild", None)
        channel = getattr(ctx, "channel", None)
        message = getattr(ctx, "message", None)
        if not guild or not channel or not message:
            return None
        return f"discord://{guild.id}/{channel.id}/{message.id}"

    @staticmethod
    def _entry_embed(title: str, entry: KnowledgeEntry) -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.green())
        embed.add_field(name="关键词", value=entry.keyword, inline=True)
        embed.add_field(name="分类", value=f"{entry.domain}/{entry.category}", inline=True)
        embed.add_field(name="来源", value=entry.source_type, inline=True)
        if entry.aliases:
            embed.add_field(name="别名", value=", ".join(entry.aliases), inline=False)
        embed.add_field(name="解释", value=entry.content[:700], inline=False)
        return embed

    @staticmethod
    def _entries_embed(title: str, entries: list[KnowledgeEntry]) -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.green())
        for entry in entries[:5]:
            alias_text = f"\n别名：{', '.join(entry.aliases)}" if entry.aliases else ""
            embed.add_field(
                name=entry.keyword,
                value=f"{entry.content[:450]}{alias_text}",
                inline=False,
            )
        return embed


async def setup(bot: commands.Bot, cfg: Config) -> None:
    cog = LoreCog(bot, cfg)
    await bot.add_cog(cog)
