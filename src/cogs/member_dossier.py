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
MAX_MENTION_LINES = 25           # 每人最多留多少条"别人提到ta"的话（发现别名用）
MIN_NAME_MATCH_LEN = 2           # 名字至少这么长才用于文本匹配，避免误命中

# !wiki_init 一次性铺底：回看更久、每频道拉更多，但仍有上限防失控
INIT_LOOKBACK_DAYS = 60          # 铺底时回看的天数
INIT_PER_CHANNEL_LIMIT = 800     # 铺底时每频道最多拉多少条
INIT_MIN_MESSAGES = 5            # 铺底时纳入档案的最低发言数
INIT_MAX_MEMBERS = 100           # 铺底时最多给多少人建档（控 LLM 成本）

PAGE_CHAR_LIMIT = 1800           # 单页字符上限（Discord 单条消息 2000，留余量）
DISPLAY_CHRONICLE_LIMIT = 30     # !wiki 展示时最多现查多少条相关大事记
DISPLAY_CHRONICLE_DAYS = 365     # 现查相关大事记回看的天数


def _build_buckets(
    messages: list[tuple[int, str, str, set[int]]],
    *,
    only_user_id: Optional[int] = None,
) -> dict[int, dict]:
    """把扁平消息整理成按成员分桶的输入。

    messages: 按时间正序的 (author_id, author_name, content, mentioned_ids)。
    每桶 = {"name", "lines"(本人发言), "mentions"(别人提到ta的话，用于发现别名)}。

    "别人提到ta"判定：消息 @ 了ta，或正文里出现了ta的名字（只用发过言的成员名，
    他们才会建档；名字至少 MIN_NAME_MATCH_LEN 长，减少误命中）。纯函数，便于单测。
    """
    id_to_name: dict[int, str] = {}
    for aid, aname, _content, _mentioned in messages:
        if aname:
            id_to_name[aid] = aname
    name_index = {
        n.lower(): uid for uid, n in id_to_name.items()
        if len(n) >= MIN_NAME_MATCH_LEN
    }

    buckets: dict[int, dict] = defaultdict(
        lambda: {"name": "", "lines": [], "mentions": []}
    )
    for aid, aname, content, mentioned in messages:
        # 本人发言
        if only_user_id is None or aid == only_user_id:
            b = buckets[aid]
            b["name"] = aname
            b["lines"].append(content)
        # 别人提到的人（别名发现素材）：@ 的 + 正文里点了名字的
        referenced = {mid for mid in mentioned if mid != aid}
        lc = content.lower()
        for name_l, uid in name_index.items():
            if uid != aid and name_l in lc:
                referenced.add(uid)
        for uid in referenced:
            if only_user_id is not None and uid != only_user_id:
                continue
            b = buckets[uid]
            if not b["name"]:
                b["name"] = id_to_name.get(uid, "")
            if aname and len(b["mentions"]) < MAX_MENTION_LINES:
                b["mentions"].append(f"{aname}：{content}")
    return buckets


def _paginate_text(text: str, *, limit: int = PAGE_CHAR_LIMIT) -> list[str]:
    """按行把长文本切成若干页，每页不超过 limit 字符。"""
    pages: list[str] = []
    buf: list[str] = []
    size = 0
    for line in text.split("\n"):
        if len(line) > limit:                       # 极端长的单行，硬切
            line = line[: limit - 1] + "…"
        if buf and size + len(line) + 1 > limit:
            pages.append("\n".join(buf))
            buf, size = [], 0
        buf.append(line)
        size += len(line) + 1
    if buf:
        pages.append("\n".join(buf))
    return pages or [text]


class DossierPaginator(discord.ui.View):
    """!wiki 档案过长时的翻页 View（◀ ▶）。只有发起人能翻页。"""

    def __init__(self, pages: list[str], *, requester_id: int) -> None:
        super().__init__(timeout=180)
        self.pages = pages
        self.requester_id = requester_id
        self.index = 0
        self.message: Optional[discord.Message] = None
        self._sync()

    def render(self) -> str:
        return f"{self.pages[self.index]}\n\n_第 {self.index + 1}/{len(self.pages)} 页_"

    def _sync(self) -> None:
        for child in self.children:
            cid = getattr(child, "custom_id", None)
            if cid == "dossier_prev":
                child.disabled = self.index <= 0
            elif cid == "dossier_next":
                child.disabled = self.index >= len(self.pages) - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "这页是别人翻开的，自己 `!wiki` 一下看菇～", ephemeral=True
            )
            return False
        return True

    # 注：pycord 的 button callback 签名是 (self, button, interaction)
    @discord.ui.button(label="◀ 上一页", style=discord.ButtonStyle.secondary,
                       custom_id="dossier_prev")
    async def prev_button(
        self, button: discord.ui.Button, interaction: discord.Interaction
    ) -> None:
        self.index = max(0, self.index - 1)
        self._sync()
        await interaction.response.edit_message(content=self.render(), view=self)

    @discord.ui.button(label="▶ 下一页", style=discord.ButtonStyle.secondary,
                       custom_id="dossier_next")
    async def next_button(
        self, button: discord.ui.Button, interaction: discord.Interaction
    ) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync()
        await interaction.response.edit_message(content=self.render(), view=self)

    async def on_timeout(self) -> None:
        self.clear_items()
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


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
                await self._update_one(
                    guild.id, uid, info["name"], info["lines"], info["mentions"]
                )
            except Exception:
                logger.exception("[dossier] update failed for %s in %s", uid, guild.name)
            await asyncio.sleep(THROTTLE_SECONDS)

    async def _update_one(
        self,
        guild_id: int,
        user_id: int,
        display_name: str,
        lines: list[str],
        references: Optional[list[str]] = None,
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
            reference_lines=references or [],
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
            await self._send_dossier(ctx, dossier)
            return

        # 还没有档案 → 当场攒一份（显式命令，值得等几秒）
        async with ctx.typing():
            dossier = await self._build_on_demand(ctx.guild, member)
        if dossier and dossier.impression:
            await self._send_dossier(ctx, dossier)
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
            await self._send_dossier(ctx, dossier, prefix="🔄 已更新\n\n")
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
                d = await self._update_one(
                    ctx.guild.id, uid, info["name"], info["lines"], info["mentions"]
                )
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
            guild.id, member.id, member.display_name, info["lines"], info["mentions"]
        )

    async def _send_dossier(
        self, ctx: commands.Context, dossier, *, prefix: str = ""
    ) -> None:
        """展示一份档案：现查全部相关大事记，长了就翻页。"""
        names = [dossier.display_name, *dossier.aliases]
        try:
            entries = await self.chronicle_service.repository.list_for_participant(
                dossier.guild_id, names,
                days=DISPLAY_CHRONICLE_DAYS, limit=DISPLAY_CHRONICLE_LIMIT,
            )
            chronicles = [e.format_for_prompt() for e in entries]
        except Exception:
            logger.exception("[dossier] chronicle lookup failed for display")
            chronicles = dossier.chronicle_refs   # 退回快照

        text = prefix + dossier.format_for_display(chronicles=chronicles)
        pages = _paginate_text(text)
        if len(pages) == 1:
            await ctx.send(pages[0])
            return
        view = DossierPaginator(pages, requester_id=ctx.author.id)
        view.message = await ctx.send(view.render(), view=view)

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
        """拉最近 N 天公开频道发言，整理成按成员分桶的档案输入。

        返回 {user_id: {"name", "lines"(本人发言), "mentions"(别人提到ta的话)}}，
        lines/mentions 始终按时间从旧到新（synth 取末尾 N 条＝最近的）。
        only_user_id 给定时只为这个人建桶（但仍扫全部消息，才能收集别人对ta的称呼）。
        newest_first=True 时按最近优先拉取（铺底/长窗口下偏向近期，再翻回正序）。
        """
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
        # 扁平收集：(author_id, author_name, content, mentioned_ids)
        flat: list[tuple[int, str, str, set[int]]] = []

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
                    content = msg.content.strip()
                    if not content or content.startswith(("!", "/", ".")):
                        continue
                    # 把 <@id> 换成名字，让"别人怎么称呼ta"在正文里可读、可发现
                    mentioned: set[int] = set()
                    for u in msg.mentions:
                        if getattr(u, "bot", False):
                            continue
                        mentioned.add(u.id)
                        content = content.replace(
                            f"<@{u.id}>", u.display_name
                        ).replace(f"<@!{u.id}>", u.display_name)
                    flat.append(
                        (msg.author.id, msg.author.display_name, content[:MAX_MSG_LEN], mentioned)
                    )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.debug("[dossier] cannot read #%s: %s", channel.name, exc)
                continue

        # newest_first 下是新→旧，翻回旧→新，保证 synth 的"末尾＝最近"语义一致
        if newest_first:
            flat.reverse()

        return _build_buckets(flat, only_user_id=only_user_id)
