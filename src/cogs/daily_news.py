"""Daily news cog — posts a satirical highlight to the 每日新闻 forum at UTC 00:00."""

from __future__ import annotations

import datetime
import logging
import random
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands, tasks

from config import Config
from services.app_services import AppServices
from services.llm_client import LLMClient
from utils.helpers import is_public_channel

logger = logging.getLogger("daily_news")

FORUM_NAME = "每日新闻"
MAX_MESSAGES = 120
MAX_MSG_LEN = 120

# assets/news_images/ relative to the project root (two levels above this file)
_NEWS_IMAGES_DIR = Path(__file__).parents[2] / "assets" / "news_images"


class DailyNewsCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config, services: AppServices) -> None:
        self.bot = bot
        self.cfg = cfg
        self.llm: LLMClient = services.llm_client
        self.daily_task.start()

    def cog_unload(self) -> None:
        self.daily_task.cancel()

    # ------------------------------------------------------------------ #
    # Scheduled task                                                       #
    # ------------------------------------------------------------------ #

    @tasks.loop(time=datetime.time(hour=23, minute=0, second=0, tzinfo=datetime.timezone.utc))  # UTC 23:00 = 伦敦夏令时 00:00 (BST/UTC+1)
    async def daily_task(self) -> None:
        # 每个 guild 独立兜底：任何一个 guild 出错都不能拖垮后面的 guild
        # （否则非确定的 guild 顺序会导致"某些服务器发了、某些没发"且每天漂移）
        for guild in self.bot.guilds:
            try:
                await self._run_for_guild(guild)
            except Exception:
                logger.exception("[daily_news] run failed for guild %s", guild.name)

    @daily_task.before_loop
    async def _before_daily_task(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------ #
    # Core pipeline                                                        #
    # ------------------------------------------------------------------ #

    async def _run_for_guild(self, guild: discord.Guild) -> None:
        forum = self._find_forum(guild)
        if not forum:
            logger.info("[daily_news] No 「%s」 forum in guild %s — skipping", FORUM_NAME, guild.name)
            return

        messages = await self._collect_messages(guild)
        if not messages:
            logger.info("[daily_news] No messages today in guild %s — skipping", guild.name)
            return

        try:
            title, body = await self._generate_news(messages)
        except Exception:
            logger.exception("[daily_news] LLM generation failed for guild %s", guild.name)
            return

        cover = self._pick_cover_image()
        try:
            if cover:
                await forum.create_thread(
                    name=title[:100],
                    content=body,
                    file=discord.File(cover),
                )
            else:
                await forum.create_thread(name=title[:100], content=body)
            logger.info("[daily_news] Posted: %s", title)
        except discord.HTTPException:
            logger.exception("[daily_news] Failed to post to forum in guild %s", guild.name)

    def _find_forum(self, guild: discord.Guild) -> Optional[discord.ForumChannel]:
        for ch in guild.channels:
            if isinstance(ch, discord.ForumChannel) and ch.name == FORUM_NAME:
                return ch
        return None

    async def _collect_messages(self, guild: discord.Guild) -> list[dict]:
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)
        collected: list[dict] = []

        for channel in guild.text_channels:
            # 只扫公开频道，私密频道（@everyone 看不到）一律跳过
            if not is_public_channel(channel):
                continue
            if not channel.permissions_for(guild.me).read_message_history:
                continue
            try:
                async for msg in channel.history(after=since, limit=200):
                    if msg.author.bot:
                        continue
                    if msg.content.startswith(("!", "/", ".")):
                        continue
                    content = msg.content.strip()
                    if not content:
                        continue
                    collected.append({
                        "channel": channel.name,
                        "author": msg.author.display_name,
                        "content": content[:MAX_MSG_LEN],
                        "ts": msg.created_at,
                    })
            except (discord.Forbidden, discord.HTTPException):
                continue

        collected.sort(key=lambda m: m["ts"])
        return collected[-MAX_MESSAGES:]

    async def _generate_news(self, messages: list[dict]) -> tuple[str, str]:
        today = datetime.date.today().strftime("%Y年%m月%d日")
        chat_log = "\n".join(
            f"[#{m['channel']}] {m['author']}: {m['content']}"
            for m in messages
        )

        system = """你是一个群友日报编辑，擅长用「突发新闻」的夸张语气，把群里的日常闲聊包装成正经新闻稿。

输出格式（严格遵守）：
第一行：标题，格式为「突发！[日期]，[人名或事件] [动词]！」，20字以内，不加任何前缀
第二行：空行
第三行起：正文

风格要求：
- 正文严肃但荒诞，用正经新闻的笔法分析聊天事件，有具体细节
- 结尾用"截至发稿时"或"分析人士指出"收尾
- 篇幅200-350字，不要分太多段
- 只选一个 highlight，不要写成综述"""

        user = f"""今天是{today}，以下是今天群里的聊天记录：

{chat_log}

请选出最值得纪念的一个 highlight，写成一篇群友日报新闻稿。"""

        content = await self.llm.chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=700,
            temperature=0.88,
            timeout=40.0,
        )

        title, body = self._parse_output(content, today)
        return title, body

    @staticmethod
    def _pick_cover_image() -> Optional[Path]:
        """Return a random image path from assets/news_images/, or None if unavailable."""
        if not _NEWS_IMAGES_DIR.is_dir():
            return None
        images = list(_NEWS_IMAGES_DIR.glob("*.[jJpPgGwWbB][pPnNiI][gGfFeE]*"))
        return random.choice(images) if images else None

    @staticmethod
    def _parse_output(content: str, today: str) -> tuple[str, str]:
        lines = content.strip().splitlines()

        # 优先：LLM 输出了 ---TITLE--- 标记
        for i, line in enumerate(lines):
            if line.strip().startswith("---TITLE---"):
                title = line.strip().replace("---TITLE---", "").strip()
                body = "\n".join(lines[:i]).strip()
                return title, body

        # 兜底：把第一个非空行当标题，其余为正文
        for i, line in enumerate(lines):
            if line.strip():
                title = line.strip()
                body = "\n".join(lines[i + 1:]).strip()
                return title, body

        return f"群友日报 · {today}", content.strip()

    # ------------------------------------------------------------------ #
    # Manual trigger (owner only)                                          #
    # ------------------------------------------------------------------ #

    @commands.command(name="daily_news")
    async def trigger_news(self, ctx: commands.Context) -> None:
        """手动触发今日新闻（仅限管理员）。"""
        if not self.cfg.admin_user_id or ctx.author.id != self.cfg.admin_user_id:
            if not (ctx.guild and ctx.author.guild_permissions.administrator):
                await ctx.send("权限不足")
                return

        if not ctx.guild:
            await ctx.send("只能在服务器里使用")
            return

        await ctx.send("📰 生成中，稍等...")
        await self._run_for_guild(ctx.guild)
        await ctx.send("完成（找不到「每日新闻」论坛频道则不会发出）")
