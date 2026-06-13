"""Member dossier cog — 给活跃群友攒"菇菇眼里的档案"，并提供 !wiki 查看。

定时任务
--------
每天 UTC 02:00 扫前一天的公开频道发言，按发言人分桶。对昨天发言够多的人，
把"昨天的发言 + 相关大事记 + 菇菇的长期记忆"喂给 LLM，**增量更新**这人的档案。
克制成本：每晚有人数上限，逐个之间 sleep 一下。

命令
----
!wiki [@某人]          查看某人的群友档案（不带参数=看自己）；没有档案则当场攒一份
!wiki_refresh @某人     管理员：立刻重扫这人最近发言、重建档案
!wiki_delete @某人      管理员：删掉这人的档案

为什么放 cog
-----------
要用 bot 拉频道历史，cog 天然持有 bot 句柄，且能用 discord 的 tasks.loop +
before_loop，与 chronicle/daily_news 一致。纯合成/存取逻辑在
services/member_dossier_service.py。
"""

from __future__ import annotations

import asyncio
import datetime
import logging
from collections import defaultdict
from typing import Optional

import discord
from discord.ext import commands, tasks

from config import Config
from services.app_services import AppServices
from services.member_dossier_service import MemberDossierService
from utils.helpers import is_public_channel

logger = logging.getLogger("member_dossier")

DAILY_SCAN_HOUR_UTC = 2          # 每天 UTC 02:00 跑（错开 chronicle 01:30 / daily_news 23:00）
MIN_DAILY_MESSAGES = 3           # 昨天至少发这么多条才纳入当晚更新
MAX_MEMBERS_PER_NIGHT = 40       # 每群每晚最多更新这么多人（控 LLM 成本）
THROTTLE_SECONDS = 2.0           # 逐人之间歇一下，别一口气打爆 LLM
ONDEMAND_LOOKBACK_DAYS = 14      # !wiki 当场攒档案时回看的天数
ONDEMAND_MIN_MESSAGES = 3        # 当场攒档案的最低发言数
MAX_MESSAGES_PER_CHANNEL = 500   # 每频道每次最多拉多少条
MAX_MSG_LEN = 200                # 单条消息截断

# !wiki_init 一次性铺底：回看更久、每频道拉更多，但仍有上限防失控
INIT_LOOKBACK_DAYS = 60          # 铺底时回看的天数
INIT_PER_CHANNEL_LIMIT = 800     # 铺底时每频道最多拉多少条
INIT_MIN_MESSAGES = 5            # 铺底时纳入档案的最低发言数
INIT_MAX_MEMBERS = 100           # 铺底时最多给多少人建档（控 LLM 成本）


class MemberDossierCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices,
    ) -> None:
        self.bot = bot
        self.cfg = cfg
        self.service: MemberDossierService = services.member_dossier_service
        self.chronicle_service = services.chronicle_service
        self.memory_manager = services.memory_manager
        self.daily_task.start()

    def cog_unload(self) -> None:
        self.daily_task.cancel()

    # ------------------------------------------------------------------
    # 定时：每晚增量更新
    # ------------------------------------------------------------------

    @tasks.loop(
        time=datetime.time(hour=DAILY_SCAN_HOUR_UTC, minute=0, second=0,
                           tzinfo=datetime.timezone.utc)
    )
    async def daily_task(self) -> None:
        """每天 UTC 02:00 用前一天的发言增量更新各群活跃成员的档案。"""
        for guild in self.bot.guilds:
            try:
                await self._update_guild(guild)
            except Exception:
                logger.exception("[dossier] nightly update failed for guild %s", guild.name)

    @daily_task.before_loop
    async def _before_daily_task(self) -> None:
        await self.bot.wait_until_ready()

    async def _update_guild(self, guild: discord.Guild) -> None:
        buckets = await self._collect_by_author(guild, days=1)
        # 昨天发言够多的人，按发言量降序，取前 N 个
        active = [
            (uid, info) for uid, info in buckets.items()
            if len(info["lines"]) >= MIN_DAILY_MESSAGES
        ]
        active.sort(key=lambda kv: len(kv[1]["lines"]), reverse=True)
        active = active[:MAX_MEMBERS_PER_NIGHT]
        if not active:
            logger.debug("[dossier] no active members for guild %s", guild.name)
            return

        logger.info("[dossier] updating %d members in guild %s", len(active), guild.name)
        for uid, info in active:
            try:
                await self._update_one(guild.id, uid, info["name"], info["lines"])
            except Exception:
                logger.exception("[dossier] update failed for %s in %s", uid, guild.name)
            await asyncio.sleep(THROTTLE_SECONDS)

    async def _update_one(
        self, guild_id: int, user_id: int, display_name: str, lines: list[str]
    ) -> Optional[object]:
        chronicles = await self._chronicles(guild_id, user_id, display_name)
        ltm_facts = await self._ltm_facts(user_id)
        return await self.service.generate_or_update(
            guild_id=guild_id,
            user_id=user_id,
            display_name=display_name,
            recent_lines=lines,
            chronicles=chronicles,
            ltm_facts=ltm_facts,
        )

    # ------------------------------------------------------------------
    # 命令
    # ------------------------------------------------------------------

    @commands.command(name="wiki")
    async def wiki(self, ctx: commands.Context, member: Optional[discord.Member] = None) -> None:
        """查看群友档案。

        用法：
            !wiki            看自己的
            !wiki @某人      看某人的
        """
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return
        member = member or ctx.author

        dossier = await self.service.get(ctx.guild.id, member.id)
        if dossier and dossier.impression:
            await ctx.send(dossier.format_for_display())
            return

        # 还没有档案 → 当场攒一份（显式命令，值得等几秒）
        async with ctx.typing():
            dossier = await self._build_on_demand(ctx.guild, member)
        if dossier and dossier.impression:
            await ctx.send(dossier.format_for_display())
        else:
            await ctx.send(
                f"还不太了解 {member.display_name} 菇～（最近发言太少，多冒泡几次再来看看）"
            )

    @commands.command(name="wiki_refresh")
    @commands.has_permissions(administrator=True)
    async def wiki_refresh(self, ctx: commands.Context, member: discord.Member) -> None:
        """管理员：立刻重扫这人最近发言、重建档案。"""
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return
        async with ctx.typing():
            dossier = await self._build_on_demand(ctx.guild, member)
        if dossier and dossier.impression:
            await ctx.send("🔄 已更新\n\n" + dossier.format_for_display())
        else:
            await ctx.send(f"没攒成（{member.display_name} 最近发言太少或 LLM 不可用）")

    @commands.command(name="wiki_delete")
    @commands.has_permissions(administrator=True)
    async def wiki_delete(self, ctx: commands.Context, member: discord.Member) -> None:
        """管理员：删掉这人的档案。"""
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return
        ok = await self.service.repository.delete(ctx.guild.id, member.id)
        await ctx.send(
            f"🗑 已删除 {member.display_name} 的档案" if ok else "没找到这人的档案"
        )

    @commands.command(name="wiki_init")
    @commands.has_permissions(administrator=True)
    async def wiki_init(self, ctx: commands.Context, force: bool = False) -> None:
        """管理员：翻一遍群里历史消息，给活跃群友一次性铺底建档。

        用法：
            !wiki_init          只给还没档案的人建档（默认）
            !wiki_init true     连已有档案的人也一并重建
        一次最多给最活跃的一批人建档，逐个之间会歇一下，整个过程可能要几分钟。
        """
        if ctx.guild is None:
            await ctx.send("只能在服务器里用（")
            return

        status = await ctx.send(
            f"📚 正在翻群里近 {INIT_LOOKBACK_DAYS} 天的消息、给活跃群友铺底建档，"
            "可能要几分钟，稍等菇～"
        )
        try:
            buckets = await self._collect_by_author(
                ctx.guild,
                days=INIT_LOOKBACK_DAYS,
                per_channel_limit=INIT_PER_CHANNEL_LIMIT,
                newest_first=True,
            )
        except Exception:
            logger.exception("[dossier] wiki_init collect failed")
            await status.edit(content="历史消息拉取失败（")
            return

        active = [
            (uid, info) for uid, info in buckets.items()
            if len(info["lines"]) >= INIT_MIN_MESSAGES
        ]
        active.sort(key=lambda kv: len(kv[1]["lines"]), reverse=True)
        active = active[:INIT_MAX_MEMBERS]
        if not active:
            await status.edit(content="没找到足够活跃的群友（历史消息太少）")
            return

        done = skipped = failed = 0
        total = len(active)
        for i, (uid, info) in enumerate(active, 1):
            if not force:
                existing = await self.service.get(ctx.guild.id, uid)
                if existing and existing.impression:
                    skipped += 1
                    continue
            try:
                d = await self._update_one(ctx.guild.id, uid, info["name"], info["lines"])
                if d:
                    done += 1
                else:
                    failed += 1
            except Exception:
                logger.exception("[dossier] wiki_init update failed for %s", uid)
                failed += 1
            if i % 5 == 0:
                await status.edit(
                    content=f"📚 铺底中… {i}/{total}（新建 {done}｜跳过 {skipped}）"
                )
            await asyncio.sleep(THROTTLE_SECONDS)

        await status.edit(
            content=(
                f"✅ 铺底完成：新建 {done}｜跳过已有 {skipped}｜失败 {failed}"
                f"｜共 {total} 个活跃群友。用 `!wiki @某人` 看看菇～"
            )
        )

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    async def _build_on_demand(
        self, guild: discord.Guild, member: discord.abc.User
    ) -> Optional[object]:
        """为单个成员现拉最近 N 天发言、攒一份档案。"""
        buckets = await self._collect_by_author(
            guild, days=ONDEMAND_LOOKBACK_DAYS, only_user_id=member.id
        )
        info = buckets.get(member.id)
        if not info or len(info["lines"]) < ONDEMAND_MIN_MESSAGES:
            return None
        return await self._update_one(
            guild.id, member.id, member.display_name, info["lines"]
        )

    async def _chronicles(
        self, guild_id: int, user_id: int, display_name: str
    ) -> list[str]:
        names = [display_name]
        existing = await self.service.get(guild_id, user_id)
        if existing:
            names.extend(existing.aliases)
        try:
            entries = await self.chronicle_service.repository.list_for_participant(
                guild_id, names, limit=5
            )
        except Exception:
            return []
        return [e.format_for_prompt() for e in entries]

    async def _ltm_facts(self, user_id: int) -> list[str]:
        if not self.memory_manager:
            return []
        try:
            ctx = await self.memory_manager.recall_user_context(user_id, limit_ltm=8)
            return [m.content for m in ctx.long_term_memories]
        except Exception:
            return []

    async def _collect_by_author(
        self,
        guild: discord.Guild,
        *,
        days: int,
        only_user_id: Optional[int] = None,
        per_channel_limit: int = MAX_MESSAGES_PER_CHANNEL,
        newest_first: bool = False,
    ) -> dict[int, dict]:
        """拉最近 N 天公开频道发言，按发言人 id 分桶。

        返回 {user_id: {"name": display_name, "lines": [content, ...]}}，
        每人的 lines 始终按时间从旧到新（synth 取末尾 N 条＝最近的）。
        only_user_id 给定时只收集这个人（!wiki 当场攒档案用）。
        newest_first=True 时按最近优先拉取（铺底/长窗口下偏向近期，再翻回正序）。
        """
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
        buckets: dict[int, dict] = defaultdict(lambda: {"name": "", "lines": []})

        for channel in guild.text_channels:
            if not is_public_channel(channel):
                continue
            if not channel.permissions_for(guild.me).read_message_history:
                continue
            try:
                async for msg in channel.history(
                    after=since,
                    limit=per_channel_limit,
                    oldest_first=not newest_first,
                ):
                    if msg.author.bot:
                        continue
                    if only_user_id is not None and msg.author.id != only_user_id:
                        continue
                    content = msg.content.strip()
                    if not content or content.startswith(("!", "/", ".")):
                        continue
                    bucket = buckets[msg.author.id]
                    bucket["name"] = msg.author.display_name
                    bucket["lines"].append(content[:MAX_MSG_LEN])
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.debug("[dossier] cannot read #%s: %s", channel.name, exc)
                continue

        # newest_first 下每桶是新→旧，翻回旧→新，保证 synth 的"末尾＝最近"语义一致
        if newest_first:
            for bucket in buckets.values():
                bucket["lines"].reverse()

        return buckets
