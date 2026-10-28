"""Chronicle cog — commands and daily scan for the group event log.

Commands
--------
!chronicle_scan [days=1]   扫描过去 N 天的消息，提取大事记
!chronicle [limit=10]      查看最近的大事记条目

Scheduled task
--------------
每天 UTC 01:30（北京时间 09:30）自动扫描前一天的消息。
"""

from __future__ import annotations

import datetime
import logging
from collections import defaultdict
from typing import Optional

import discord
from discord.ext import commands, tasks

from config import Config
from services.app_services import AppServices
from services.chronicle_service import ChronicleService
from utils.helpers import is_public_channel

logger = logging.getLogger("chronicle")

MAX_MESSAGES_PER_CHANNEL = 500   # 每个频道最多取多少条
MAX_MSG_LEN = 200                 # 单条消息截断长度


class ChronicleCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.chronicle_service: ChronicleService = services.chronicle_service
        self.daily_task.start()

    def cog_unload(self) -> None:
        self.daily_task.cancel()

    # ------------------------------------------------------------------
    # Scheduled daily scan
    # ------------------------------------------------------------------

    @tasks.loop(
        time=datetime.time(hour=1, minute=30, second=0, tzinfo=datetime.timezone.utc)
    )
    async def daily_task(self) -> None:
        """每天 UTC 01:30 自动扫描前一天的消息。"""
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        for guild in self.bot.guilds:
            logger.info("[chronicle] Auto-scanning guild %s for %s", guild.name, yesterday)
            try:
                messages = await self._collect_messages(guild, days=1)
                day_msgs = [m for m in messages if m["ts"].strftime("%Y-%m-%d") == yesterday]
                if day_msgs:
                    created = await self.chronicle_service.scan_and_store(
                        day_msgs, guild.id, yesterday
                    )
                    logger.info(
                        "[chronicle] Auto-scan done for guild %s: %d events stored",
                        guild.name, len(created),
                    )
            except Exception:
                logger.exception("[chronicle] Auto-scan failed for guild %s", guild.name)

    @daily_task.before_loop
    async def _before_daily_task(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @commands.command(name="chronicle_scan")
    @commands.has_permissions(administrator=True)
    async def chronicle_scan(self, ctx: commands.Context, days: int = 1) -> None:
        """扫描过去 N 天的消息，提取群内大事记。

        用法：
            !chronicle_scan        扫描昨天（默认）
            !chronicle_scan 7      扫描过去7天
        """
        if days < 1 or days > 90:
            await ctx.send("天数范围：1–90")
            return

        guild = ctx.guild
        status_msg = await ctx.send(
            f"正在从 Discord 拉取过去 {days} 天的消息，稍等（"
        )

        try:
            messages = await self._collect_messages(guild, days=days)
        except Exception:
            logger.exception("[chronicle_scan] Failed to collect messages")
            await status_msg.edit(content="消息拉取失败（")
            return

        if not messages:
            await status_msg.edit(content=f"过去 {days} 天没有可扫描的消息")
            return

        # 按日期分组
        by_date: dict[str, list[dict]] = defaultdict(list)
        for m in messages:
            by_date[m["ts"].strftime("%Y-%m-%d")].append(m)

        await status_msg.edit(
            content=f"拉取到 {len(messages)} 条消息，共 {len(by_date)} 天，开始 LLM 提取…"
        )

        all_created = []
        skipped_dates = []
        for date_str in sorted(by_date.keys()):
            day_msgs = sorted(by_date[date_str], key=lambda m: m["ts"])
            created = await self.chronicle_service.scan_and_store(
                day_msgs, guild.id, date_str
            )
            if created is None:
                skipped_dates.append(date_str)  # 该日期已存在且未 force
            else:
                all_created.extend(created)

        # 结果报告
        lines = [
            f"✅ 扫描完成 | 消息 {len(messages)} 条 | 新增大事记 {len(all_created)} 条"
        ]
        if skipped_dates:
            lines.append(f"⏭ 跳过已扫描日期：{', '.join(skipped_dates)}")
        if all_created:
            lines.append("")
            for e in all_created[:20]:
                lines.append(f"• [{e.event_date}] {e.description}")
            if len(all_created) > 20:
                lines.append(f"（还有 {len(all_created) - 20} 条…）")

        # 避免消息超长
        report = "\n".join(lines)
        if len(report) > 1900:
            report = report[:1900] + "\n…（截断）"
        await status_msg.edit(content=report)

    @commands.command(name="chronicle")
    async def show_chronicle(self, ctx: commands.Context, limit: int = 10) -> None:
        """查看最近的大事记。

        用法：
            !chronicle        最近 10 条
            !chronicle 20     最近 20 条
        """
        guild_id = ctx.guild.id if ctx.guild else None
        if not guild_id:
            await ctx.send("只能在服务器里用（")
            return

        limit = max(1, min(limit, 30))
        entries = await self.chronicle_service.repository.list_recent(
            guild_id, days=90, limit=limit
        )

        if not entries:
            await ctx.send("还没有大事记，用 `!chronicle_scan` 先扫一次（")
            return

        lines = [f"📖 本群大事记（最近 {len(entries)} 条）\n"]
        for e in entries:
            lines.append(f"• [{e.event_date}] {e.description}")

        await ctx.send("\n".join(lines))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _collect_messages(
        self, guild: discord.Guild, *, days: int
    ) -> list[dict]:
        """从 guild 所有可访问的文字频道拉取最近 N 天的消息。"""
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
        collected: list[dict] = []

        for channel in guild.text_channels:
            # 只扫公开频道，私密频道（@everyone 看不到）一律跳过
            if not is_public_channel(channel):
                continue
            if not channel.permissions_for(guild.me).read_message_history:
                continue
            try:
                async for msg in channel.history(
                    after=since,
                    limit=MAX_MESSAGES_PER_CHANNEL,
                    oldest_first=True,
                ):
                    if msg.author.bot:
                        continue
                    if msg.content.startswith(("!", "/", ".")):
                        continue
                    content = msg.content.strip()
                    if not content:
                        continue
                    collected.append({
                        "author": msg.author.display_name,
                        "content": content[:MAX_MSG_LEN],
                        "channel": channel.name,
                        "ts": msg.created_at.replace(tzinfo=None),  # naive UTC
                    })
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.debug(
                    "[chronicle] Cannot read #%s: %s", channel.name, exc
                )
                continue

        collected.sort(key=lambda m: m["ts"])
        return collected
