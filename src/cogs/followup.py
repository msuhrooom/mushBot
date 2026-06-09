"""Follow-up cog — 派发到点的回访 + 管理命令。

职责
----
1. 一个 tasks.loop 派发循环：每隔 DISPATCH_INTERVAL 秒查一次"到点"的回访，
   原子领取后按菇菇当下语气渲染，再在原频道 @ 那个人发出去。
2. 管理命令：
     !followup_test [seconds]   给自己排一条 N 秒后的回访（默认 30 秒）
     !followups                 查看本群所有待发回访
     !followup_cancel <id>      取消一条待发回访
     !clearfollowups            清空本群所有待发回访（需管理员）

检测（"待会去超市"→自动排程）挂在 cogs/ai_chat.py 的消息管道上；
排程/存储/渲染逻辑在 services/followup_service.py。

为什么派发放在 cog
------------------
派发要用 self.bot.get_channel() 发消息，cog 天然持有 bot 句柄，且能用
discord 的 tasks.loop + before_loop(wait_until_ready)，与 chronicle/daily_news
的做法一致。纯排程/存储逻辑则在 services/followup_service.py。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import discord
from discord.ext import commands, tasks

from chat.mood.mood_manager import mood_manager
from config import Config
from services.app_services import AppServices
from services.followup_service import FollowupEntry, FollowupService

logger = logging.getLogger("followup")

DISPATCH_INTERVAL = 20      # 派发循环间隔（秒）；生产可放宽到 60
MAX_TEST_DELAY = 86400      # !followup_test 最大延迟 1 天，防手滑
# 仅允许 @ 目标用户，避免回访正文里万一带了 @everyone 之类
_ALLOWED_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True)


class FollowupCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.followup_service: FollowupService = services.followup_service
        self.dispatch_loop.start()

    def cog_unload(self) -> None:
        self.dispatch_loop.cancel()

    # ------------------------------------------------------------------
    # 派发循环
    # ------------------------------------------------------------------

    @tasks.loop(seconds=DISPATCH_INTERVAL)
    async def dispatch_loop(self) -> None:
        """领取所有到点的回访并发送。"""
        try:
            due = await self.followup_service.claim_due(datetime.utcnow())
        except Exception:
            logger.exception("[followup] claim_due failed")
            return

        for entry in due:
            try:
                await self._deliver(entry)
            except Exception:
                logger.exception("[followup] deliver failed for %s", entry.entry_id)

    @dispatch_loop.before_loop
    async def _before_dispatch(self) -> None:
        await self.bot.wait_until_ready()

    async def _deliver(self, entry: FollowupEntry) -> None:
        """在原频道 @ 目标用户发出回访正文。"""
        channel = self.bot.get_channel(entry.channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(entry.channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                logger.warning(
                    "[followup] channel %s unavailable for %s: %s",
                    entry.channel_id, entry.entry_id, exc,
                )
                return

        if not isinstance(channel, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
            logger.warning(
                "[followup] channel %s not sendable for %s", entry.channel_id, entry.entry_id
            )
            return

        # 触发时按菇菇当下心情把回访语过一遍 LLM（无 LLM/失败则用存好的文案）
        try:
            mood = mood_manager.get_mood_state(entry.guild_id).current_mood.value
        except Exception:
            mood = None
        text = await self.followup_service.render_text(entry, mood=mood)

        content = f"<@{entry.user_id}> {text}"
        await channel.send(content, allowed_mentions=_ALLOWED_MENTIONS)
        logger.info(
            "[followup] delivered %s to %s in #%s",
            entry.entry_id, entry.user_name, getattr(channel, "name", entry.channel_id),
        )

    # ------------------------------------------------------------------
    # 命令
    # ------------------------------------------------------------------

    @commands.command(name="followup_test")
    async def followup_test(self, ctx: commands.Context, seconds: int = 30) -> None:
        """给自己排一条 N 秒后的回访，用于实测派发链路。

        用法：
            !followup_test        30 秒后回访自己
            !followup_test 90     90 秒后
        """
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return
        if seconds < 5 or seconds > MAX_TEST_DELAY:
            await ctx.send(f"延迟范围：5 – {MAX_TEST_DELAY} 秒")
            return

        due_at = datetime.utcnow() + timedelta(seconds=seconds)
        entry = await self.followup_service.schedule(
            guild_id=ctx.guild.id,
            channel_id=ctx.channel.id,
            user_id=ctx.author.id,
            user_name=ctx.author.display_name,
            follow_up_text="刚才那条测试回访到点啦菇～（这条是 !followup_test 排的）",
            due_at=due_at,
            kind="test",
            trigger_text=f"!followup_test {seconds}",
        )
        await ctx.send(
            f"⏰ 已排程，{seconds} 秒后回访你 | id `{entry.entry_id}`"
        )

    @commands.command(name="followups")
    async def list_followups(self, ctx: commands.Context) -> None:
        """查看本群所有待发回访。"""
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return

        entries = await self.followup_service.list_pending(ctx.guild.id)
        if not entries:
            await ctx.send("当前没有待发回访（用 `!followup_test` 排一条试试）")
            return

        now = datetime.utcnow()
        lines = [f"⏳ 待发回访（{len(entries)} 条）\n"]
        for e in entries:
            remaining = e.due_at - now
            mins = max(0, int(remaining.total_seconds() // 60))
            lines.append(
                f"• `{e.entry_id}` → {e.user_name} | {mins} 分钟后 | {e.follow_up_text[:40]}"
            )

        report = "\n".join(lines)
        if len(report) > 1900:
            report = report[:1900] + "\n…（截断）"
        await ctx.send(report)

    @commands.command(name="followup_cancel")
    async def cancel_followup(self, ctx: commands.Context, entry_id: str) -> None:
        """取消一条待发回访。

        用法：
            !followup_cancel <id>     id 见 !followups
        """
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return

        ok = await self.followup_service.cancel(entry_id, guild_id=ctx.guild.id)
        if ok:
            await ctx.send(f"已取消回访 `{entry_id}`")
        else:
            await ctx.send(f"没找到待发的回访 `{entry_id}`（可能已发出或已取消）")

    @commands.command(name="clearfollowups")
    @commands.has_permissions(administrator=True)
    async def clear_followups(self, ctx: commands.Context) -> None:
        """清空本群所有回访（含已发出的，测试复位用，需管理员）。"""
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return
        n = await self.followup_service.clear_all(ctx.guild.id)
        await ctx.send(f"🧹 已清空本群全部回访（含已发出）共 {n} 条，每日上限计数已复位")
