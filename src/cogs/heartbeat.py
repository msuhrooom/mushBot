"""Heartbeat cog — 让菇菇偶尔自发开口（Phase 0：空转只打日志）。

每隔 HEARTBEAT_INTERVAL 分钟扫一遍公开频道，挑出"冷场候选"，交给
HeartbeatService 决定说不说。Phase 0 不真发，只打日志：

    [heartbeat][DRY] would speak in #闲聊 | mode=revive | «...» | (reason)

先把"冷场窗口 / 频率 / 沉默率"调到体感舒服，再开 Phase 1 真发。

为什么放 cog
-----------
要用 bot 拉频道历史、（将来）发消息，cog 天然持有 bot 句柄，且能用
discord 的 tasks.loop + before_loop，与 followup/chronicle 一致。
纯判断/决策逻辑在 services/heartbeat_service.py。

护栏（很克制档）
---------------
- 整轮：安静时段（本地 23:00–08:00）直接跳过
- 每频道：今天已开口过 → 跳过（每日上限）
- 每频道：上次 LLM 决策不足 eval_cooldown → 跳过（控成本）
- 冷场判定：安静 ≥ lull_minutes、最后人类消息在 active_within_hours 内、
  菇菇近 self_quiet_hours 没说过话
- LLM 决策强偏"不说"
"""

from __future__ import annotations

import datetime as dt
import logging
import time

import discord
from discord.ext import commands, tasks

from config import Config
from services.app_services import AppServices
from services.heartbeat_service import HeartbeatService
from utils.helpers import is_public_channel

logger = logging.getLogger("heartbeat")

HISTORY_LIMIT = 8       # 每个候选频道最多看最近几条
MAX_LINE_CHARS = 200


class HeartbeatCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.service: HeartbeatService = services.heartbeat_service
        self.enabled: bool = getattr(cfg, "heartbeat_enabled", False)
        self.dry_run: bool = getattr(cfg, "heartbeat_dry_run", True)
        self.local_offset: int = getattr(cfg, "followup_local_utc_offset", 8)
        self.eval_cooldown_s: int = getattr(cfg, "heartbeat_eval_cooldown_minutes", 60) * 60
        self.max_per_day: int = getattr(cfg, "heartbeat_max_per_channel_per_day", 1)

        # channel_id -> 当天主动开口次数所在的本地日期（每日上限用）
        self._spoke_on: dict[int, dt.date] = {}
        self._spoke_count: dict[int, int] = {}
        # channel_id -> 上次 LLM 决策的 time.time()（决策冷却用）
        self._last_eval: dict[int, float] = {}

        interval = max(1, getattr(cfg, "heartbeat_interval_minutes", 20))
        self.heartbeat_loop.change_interval(minutes=interval)
        if self.enabled:
            self.heartbeat_loop.start()

    def cog_unload(self) -> None:
        self.heartbeat_loop.cancel()

    # ------------------------------------------------------------------
    # 循环
    # ------------------------------------------------------------------

    @tasks.loop(minutes=20)
    async def heartbeat_loop(self) -> None:
        if self.service.is_quiet_now():
            return  # 安静时段，整轮跳过
        for guild in self.bot.guilds:
            for channel in guild.text_channels:
                try:
                    await self._consider_channel(channel)
                except Exception:
                    logger.exception("[heartbeat] consider failed for #%s", channel.name)

    @heartbeat_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # 单频道考察
    # ------------------------------------------------------------------

    def _local_today(self) -> dt.date:
        return (dt.datetime.utcnow() + dt.timedelta(hours=self.local_offset)).date()

    async def _consider_channel(self, channel: discord.TextChannel) -> None:
        cid = channel.id
        # --- 廉价门，按从便宜到贵排 ---
        if not is_public_channel(channel):
            return
        perms = channel.permissions_for(channel.guild.me)
        if not (perms.read_message_history and perms.send_messages):
            return
        if self._spoke_on.get(cid) == self._local_today() \
                and self._spoke_count.get(cid, 0) >= self.max_per_day:
            return  # 今天已达每频道上限
        now_t = time.time()
        if now_t - self._last_eval.get(cid, 0.0) < self.eval_cooldown_s:
            return  # 决策冷却中

        # --- 拉历史，算最后人类/菇菇消息时间 + 最近几条 ---
        last_human_at: dt.datetime | None = None
        last_bot_at: dt.datetime | None = None
        lines: list[str] = []
        async for msg in channel.history(limit=HISTORY_LIMIT):
            ts = msg.created_at.replace(tzinfo=None)  # naive UTC
            if msg.author.id == self.bot.user.id:
                last_bot_at = last_bot_at or ts
                continue
            if msg.author.bot:
                continue
            content = msg.content.strip()
            if not content or content.startswith(("!", "/", ".")):
                continue
            last_human_at = last_human_at or ts
            lines.append(f"{msg.author.display_name}: {content[:MAX_LINE_CHARS]}")
        lines.reverse()  # oldest -> newest

        now = dt.datetime.utcnow()
        if not self.service.is_lull(now=now, last_human_at=last_human_at, last_bot_at=last_bot_at):
            return

        # --- 命中冷场候选 → LLM 决策 ---
        self._last_eval[cid] = now_t
        decision = await self.service.decide(lines)
        if not decision.speak:
            logger.debug("[heartbeat] #%s stay silent (%s)", channel.name, decision.reason)
            return

        # --- Phase 0：只打日志，不真发 ---
        self._mark_spoke(cid)
        if self.dry_run:
            logger.info(
                "[heartbeat][DRY] would speak in #%s | mode=%s | «%s» | (%s)",
                channel.name, decision.mode, decision.message, decision.reason,
            )
        else:
            # Phase 1 会在这里走发送闸门真正发出去
            logger.info(
                "[heartbeat] (send path not wired yet) #%s | mode=%s | «%s»",
                channel.name, decision.mode, decision.message,
            )

    def _mark_spoke(self, cid: int) -> None:
        today = self._local_today()
        if self._spoke_on.get(cid) != today:
            self._spoke_on[cid] = today
            self._spoke_count[cid] = 0
        self._spoke_count[cid] += 1
