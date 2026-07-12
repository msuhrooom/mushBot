"""maimai DX 查分 cog —— 落雪咖啡屋（LXNS）查分器的 Slash 命令入口。

命令
----
/mai link  <friend_code>   绑定你的舞萌 DX 好友码（会先校验一次）
/mai unlink                解绑
/mai b50   [user]          查 Best 50，渲染成一张成绩卡图片；不带 user = 查自己

这是本项目第一个 Slash 命令。命令组 `mai` 是类级别的 SlashCommandGroup，Pycord 会
自动把子命令注册上去。是否秒生效取决于 bot 是否配了 debug_guilds（见 bot.py）。

纯逻辑（API 调用、绑定存取、生图）都在 services 层：
    - services/maimai_service.py      : LXNS 客户端 + 绑定仓库
    - services/maimai_b50_image.py    : Pillow 渲染 B50 图
"""

import io
import logging
from typing import Optional

import discord
from discord.ext import commands

from config import Config
from services.app_services import AppServices
from services.maimai_service import LxnsApiError

logger = logging.getLogger("maimai")


def _parse_friend_code(raw: str) -> Optional[int]:
    """从用户输入里抠出好友码（只留数字）。舞萌好友码是 15 位。"""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None
    return int(digits)


class MaimaiCog(commands.Cog):
    # 类级别命令组：Pycord 自动收集下面的子命令
    mai = discord.SlashCommandGroup("mai", "舞萌 DX 查分（落雪咖啡屋）")

    def __init__(self, bot: commands.Bot, cfg: Config, services: AppServices) -> None:
        self.bot = bot
        self.cfg = cfg
        self.service = services.maimai_service
        # 有官方素材包用贴图版（还原官方观感），否则回退纯自绘版
        self.renderer = services.maimai_b50_pack_renderer or services.maimai_b50_renderer

    def _require_configured(self) -> Optional[str]:
        """服务没配开发者密钥时给一句提示，配了返回 None。"""
        if not self.service.configured:
            return "查分功能还没配置好（缺 LXNS 开发者密钥），去戳管理员设置 `MAIMAI_LXNS_TOKEN`。"
        return None

    # ------------------------------- link -------------------------------
    @mai.command(name="link", description="绑定你的舞萌 DX 好友码")
    async def link(
        self,
        ctx: discord.ApplicationContext,
        friend_code: discord.Option(str, "你的 15 位好友码"),  # type: ignore[valid-type]
    ) -> None:
        warn = self._require_configured()
        if warn:
            await ctx.respond(warn, ephemeral=True)
            return

        code = _parse_friend_code(friend_code)
        if code is None:
            await ctx.respond("好友码得是一串数字哦，再看看。", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)
        try:
            player = await self.service.bind(ctx.author.id, code)
        except LxnsApiError as exc:
            await ctx.followup.send(f"绑定失败：{exc}", ephemeral=True)
            return
        except Exception:  # noqa: BLE001
            logger.exception("maimai link failed")
            await ctx.followup.send("绑定出错了，稍后再试。", ephemeral=True)
            return

        await ctx.followup.send(
            f"绑定成功！好友码 `{code}` → **{player.name}**（Rating {player.rating}）。"
            f"现在可以用 `/mai b50` 查分了。",
            ephemeral=True,
        )

    # ------------------------------ unlink ------------------------------
    @mai.command(name="unlink", description="解绑你的舞萌 DX 好友码")
    async def unlink(self, ctx: discord.ApplicationContext) -> None:
        removed = await self.service.unbind(ctx.author.id)
        if removed:
            await ctx.respond("已解绑。", ephemeral=True)
        else:
            await ctx.respond("你本来就没绑定好友码。", ephemeral=True)

    async def _resolve_friend_code(
        self, ctx: discord.ApplicationContext, target: str
    ) -> Optional[int]:
        """把 b50 的可选参数解析成好友码。解析不出时直接回复用户并返回 None。

        - 空          -> 查自己绑定的
        - @提及/用户ID -> 查那个 Discord 用户绑定的
        - 15 位数字   -> 当作好友码直接用
        """
        if not target:
            code = await self.service.get_friend_code(ctx.author.id)
            if code is None:
                await ctx.respond("你还没绑定好友码，用 `/mai link` 绑定。", ephemeral=True)
            return code

        digits = "".join(ch for ch in target if ch.isdigit())
        is_mention = "<@" in target
        # Discord 雪花 ID 是 17-19 位；舞萌好友码是 15 位
        if is_mention or (digits and len(digits) >= 17):
            if not digits:
                await ctx.respond("没认出要查的人，试试直接 @ 或填好友码。", ephemeral=True)
                return None
            code = await self.service.get_friend_code(int(digits))
            if code is None:
                await ctx.respond("那个人还没绑定好友码。", ephemeral=True)
            return code
        if digits:
            return int(digits)
        await ctx.respond("填 `@某人` 或好友码，或留空查自己。", ephemeral=True)
        return None

    # ------------------------------- b50 --------------------------------
    @mai.command(name="b50", description="查询舞萌 DX Best 50")
    async def b50(
        self,
        ctx: discord.ApplicationContext,
        # 用 string 参数而非 Member 参数：规避 pycord 对 user 类型 option 的 issubclass bug，
        # 顺便更灵活——可 @某人、可直接填好友码、留空查自己。
        target: discord.Option(  # type: ignore[valid-type]
            str, "@某人 或 直接填好友码；留空查自己", required=False, default=""
        ),
    ) -> None:
        warn = self._require_configured()
        if warn:
            await ctx.respond(warn, ephemeral=True)
            return

        friend_code = await self._resolve_friend_code(ctx, (target or "").strip())
        if friend_code is None:
            return  # _resolve_friend_code 已回复原因

        await ctx.defer()
        try:
            player, bests = await self.service.fetch_b50(friend_code)
        except LxnsApiError as exc:
            await ctx.followup.send(f"查分失败：{exc}", ephemeral=True)
            return
        except Exception:  # noqa: BLE001
            logger.exception("maimai b50 fetch failed")
            await ctx.followup.send("查分出错了，稍后再试。", ephemeral=True)
            return

        if not bests.standard and not bests.dx:
            await ctx.followup.send(
                "这个玩家还没有缓存的成绩（需要先在查分器同步一次数据）。",
                ephemeral=True,
            )
            return

        try:
            png = await self.renderer.render(player, bests)
        except Exception:  # noqa: BLE001
            logger.exception("maimai b50 render failed")
            await ctx.followup.send("出图失败了，稍后再试。", ephemeral=True)
            return

        file = discord.File(io.BytesIO(png), filename=f"b50_{friend_code}.png")
        await ctx.followup.send(
            content=f"**{player.name}** 的 Best 50 · Rating {player.rating}",
            file=file,
        )
