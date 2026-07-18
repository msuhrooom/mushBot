"""ONGEKI b110 查分 cog。

命令
----
/ongeki link  <UID>     绑定你的 ONGEKI 用户 ID（会先校验一次）
/ongeki unlink          解绑
/ongeki b110  [user]    查 b110 成绩图；@某人 / 填 UID / 留空查自己

跟 maimai cog 一个套路：命令组 `ongeki` 是类级别 SlashCommandGroup，纯逻辑
（校验、绑定存取、出图）都在 services/ongeki_service.py。出图由自建渲染服务负责，
本 cog 只负责把 PNG 丢给 Discord。
"""

import io
import logging
from typing import Optional

import discord
from discord.ext import commands

from config import Config
from services.app_services import AppServices
from services.ongeki_service import OngekiApiError

logger = logging.getLogger("ongeki")


class OngekiCog(commands.Cog):
    ongeki = discord.SlashCommandGroup("ongeki", "ONGEKI b110 查分")

    def __init__(self, bot: commands.Bot, cfg: Config, services: AppServices) -> None:
        self.bot = bot
        self.cfg = cfg
        self.service = services.ongeki_service

    def _require_configured(self) -> Optional[str]:
        if not self.service.configured:
            return "b110 查分还没配置好（缺渲染服务地址），去戳管理员设置 `ONGEKI_B110_API`。"
        return None

    # ------------------------------- link -------------------------------
    @ongeki.command(name="link", description="绑定你的 ONGEKI 用户 ID")
    async def link(
        self,
        ctx: discord.ApplicationContext,
        uid: discord.Option(str, "你的 ONGEKI UID（数字）"),  # type: ignore[valid-type]
    ) -> None:
        warn = self._require_configured()
        if warn:
            await ctx.respond(warn, ephemeral=True)
            return

        digits = "".join(ch for ch in uid if ch.isdigit())
        if not digits:
            await ctx.respond("UID 得是一串数字哦，再看看。", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)
        try:
            player = await self.service.bind(ctx.author.id, int(digits))
        except OngekiApiError as exc:
            await ctx.followup.send(f"绑定失败：{exc}", ephemeral=True)
            return
        except Exception:  # noqa: BLE001
            logger.exception("ongeki link failed")
            await ctx.followup.send("绑定出错了，稍后再试。", ephemeral=True)
            return

        await ctx.followup.send(
            f"绑定成功！UID `{digits}` → **{player.name}**（Rating {player.rating_str}）。"
            f"现在可以用 `/ongeki b110` 查分了。",
            ephemeral=True,
        )

    # ------------------------------ unlink ------------------------------
    @ongeki.command(name="unlink", description="解绑你的 ONGEKI 用户 ID")
    async def unlink(self, ctx: discord.ApplicationContext) -> None:
        removed = await self.service.unbind(ctx.author.id)
        await ctx.respond("已解绑。" if removed else "你本来就没绑定 UID。", ephemeral=True)

    async def _resolve_uid(self, ctx: discord.ApplicationContext, target: str) -> Optional[int]:
        """空=查自己；@提及/雪花ID=查那个 Discord 用户；纯数字=当 UID 直接用。"""
        if not target:
            uid = await self.service.get_uid(ctx.author.id)
            if uid is None:
                await ctx.respond("你还没绑定 UID，用 `/ongeki link` 绑定。", ephemeral=True)
            return uid

        digits = "".join(ch for ch in target if ch.isdigit())
        is_mention = "<@" in target
        # Discord 雪花 ID 17-19 位；ONGEKI uid 通常远小于这个
        if is_mention or (digits and len(digits) >= 17):
            if not digits:
                await ctx.respond("没认出要查的人，试试直接 @ 或填 UID。", ephemeral=True)
                return None
            uid = await self.service.get_uid(int(digits))
            if uid is None:
                await ctx.respond("那个人还没绑定 UID。", ephemeral=True)
            return uid
        if digits:
            return int(digits)
        await ctx.respond("填 `@某人` 或 UID，或留空查自己。", ephemeral=True)
        return None

    # ------------------------------- b110 -------------------------------
    @ongeki.command(name="b110", description="查询 ONGEKI b110 成绩图")
    async def b110(
        self,
        ctx: discord.ApplicationContext,
        target: discord.Option(  # type: ignore[valid-type]
            str, "@某人 或 直接填 UID；留空查自己", required=False, default=""
        ),
    ) -> None:
        warn = self._require_configured()
        if warn:
            await ctx.respond(warn, ephemeral=True)
            return

        uid = await self._resolve_uid(ctx, (target or "").strip())
        if uid is None:
            return  # _resolve_uid 已回复原因

        await ctx.defer()
        try:
            png = await self.service.fetch_b110_png(uid)
        except OngekiApiError as exc:
            await ctx.followup.send(f"查分失败：{exc}", ephemeral=True)
            return
        except Exception:  # noqa: BLE001
            logger.exception("ongeki b110 failed")
            await ctx.followup.send("出图失败了，稍后再试。", ephemeral=True)
            return

        file = discord.File(io.BytesIO(png), filename=f"b110_{uid}.png")
        await ctx.followup.send(file=file)
