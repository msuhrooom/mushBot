"""基于官方素材包的 Best 50 渲染器（PRISM 主题，还原 maimaiDX 观感）。

与自绘版（maimai_b50_image.py）的区别
--------------------------------------
这一版**贴官方素材图**：难度卡底 b50_score_*.png、评级章 UI_TTR_Rank_*、FC/FS 图标
UI_MSS_MBase_Icon_*、DX 星、PRISM 背景 b50.png、官方字体 Torus，坐标沿用 maimaiDX
的布局。效果跟落雪/mai-bot 生成的图基本一致。

素材来自 Yuri-YuzuChaN/maimaiDX 的资源包（SEGA 版权，使用者自负），放在
config.maimai_resource_dir（默认 data/maimai/resource），目录结构：
    resource/mai/pic/...        UI 素材（含主题子目录 prism_plus/）
    resource/font/...           字体
曲绘仍从 LXNS CDN 拉（不用素材包里几百 MB 的 cover 目录）。

没有素材包时本类 available=False，上层会自动回退到自绘版。
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
from typing import Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

from services.maimai_service import ASSET_BASE, MaimaiBests, MaimaiPlayer, MaimaiScore

logger = logging.getLogger("maimai")

# 难度序号 -> 卡底文件
DIFF_FILE = ["b50_score_basic", "b50_score_advanced", "b50_score_expert",
             "b50_score_master", "b50_score_remaster"]
# 评级 -> 评级章文件后缀（主题目录下 UI_TTR_Rank_{code}.png）
RANK_CODE = {
    "sssp": "SSSp", "sss": "SSS", "ssp": "SSp", "ss": "SS", "sp": "Sp", "s": "S",
    "aaa": "AAA", "aa": "AA", "a": "A", "bbb": "BBB", "bb": "BB", "b": "B",
    "c": "C", "d": "D",
}
FC_CODE = {"app": "APp", "ap": "AP", "fcp": "FCp", "fc": "FC"}
FS_CODE = {"fsdp": "FSDp", "fsd": "FSD", "fsp": "FSp", "fs": "FS", "sync": "Sync"}

# 布局（沿用 maimaiDX：画在 1400×1600 的 b50.png 上）
COLS = 5
COL_DX = 276
ROW_DY = 114
B35_ORIGIN = (16, 235)
B15_ORIGIN = (16, 1085)


class B50PackRenderer:
    def __init__(
        self,
        *,
        resource_dir: str,
        cache_dir: str = "data/maimai",
        theme: str = "prism_plus",
    ) -> None:
        self.res = resource_dir
        self.theme = theme
        self.pic = os.path.join(resource_dir, "mai", "pic")
        self.jacket_dir = os.path.join(cache_dir, "jackets")
        self.portrait_dir = os.path.join(cache_dir, "portrait")
        os.makedirs(self.jacket_dir, exist_ok=True)
        os.makedirs(self.portrait_dir, exist_ok=True)
        self._sprite_cache: dict[str, Image.Image] = {}
        self._font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self.available = self._check_assets()

    # ----------------------------- 资源探测 -----------------------------
    def _check_assets(self) -> bool:
        need = [
            os.path.join(self.pic, self.theme, "b50.png"),
            os.path.join(self.pic, "b50_score_master.png"),
            os.path.join(self.pic, self.theme, "UI_TTR_Rank_SSSp.png"),
            os.path.join(self.res, "font", "Torus SemiBold.otf"),
        ]
        missing = [p for p in need if not os.path.exists(p)]
        if missing:
            logger.info("maimai 素材包不完整，B50 走自绘版。缺: %s",
                        ", ".join(os.path.basename(p) for p in missing))
            return False
        return True

    # ------------------------------- 字体 -------------------------------
    def _font(self, name: str, size: int) -> ImageFont.FreeTypeFont:
        key = (name, size)
        if key not in self._font_cache:
            self._font_cache[key] = ImageFont.truetype(
                os.path.join(self.res, "font", name), size)
        return self._font_cache[key]

    def _torus(self, size: int) -> ImageFont.FreeTypeFont:
        return self._font("Torus SemiBold.otf", size)

    def _han(self, size: int) -> ImageFont.FreeTypeFont:
        # 曲名用圆体（含中日字形）
        try:
            return self._font("ResourceHanRoundedCN-Bold.ttf", size)
        except OSError:
            return self._torus(size)

    # ------------------------------ 素材加载 -----------------------------
    def _sprite(self, *parts: str) -> Optional[Image.Image]:
        rel = os.path.join(*parts)
        if rel in self._sprite_cache:
            return self._sprite_cache[rel]
        path = os.path.join(self.pic, rel)
        try:
            img = Image.open(path).convert("RGBA")
        except Exception:  # noqa: BLE001
            img = None
        self._sprite_cache[rel] = img
        return img

    @staticmethod
    def _paste(canvas: Image.Image, sprite: Optional[Image.Image],
               x: int, y: int, w: int, h: int) -> None:
        if sprite is None:
            return
        s = sprite.resize((w, h), Image.LANCZOS)
        canvas.paste(s, (x, y), s)

    # --------------------------- 对外入口 ---------------------------
    async def render(self, player: MaimaiPlayer, bests: MaimaiBests) -> bytes:
        scores = bests.standard + bests.dx
        song_ids = {s.song_id for s in scores if s.song_id}
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            jackets, avatar, plate = await asyncio.gather(
                self._download_jackets(client, song_ids),
                self._download_portrait(client, "icon", player.icon_id),
                self._download_portrait(client, "plate", player.plate_id),
            )
        return await asyncio.to_thread(self._draw, player, bests, jackets, avatar, plate)

    async def _download_jackets(self, client: httpx.AsyncClient,
                                song_ids: set[int]) -> dict[int, Image.Image]:
        result: dict[int, Image.Image] = {}
        sem = asyncio.Semaphore(8)

        async def one(sid: int) -> None:
            img = await self._get_cached(client, sem, self.jacket_dir, sid,
                                         f"{ASSET_BASE}/jacket/{sid}.png")
            if img is not None:
                result[sid] = img

        await asyncio.gather(*(one(sid) for sid in song_ids))
        return result

    async def _download_portrait(self, client: httpx.AsyncClient, kind: str,
                                 asset_id: int) -> Optional[Image.Image]:
        if not asset_id:
            return None
        sem = asyncio.Semaphore(1)
        return await self._get_cached(client, sem, self.portrait_dir, asset_id,
                                      f"{ASSET_BASE}/{kind}/{asset_id}.png")

    async def _get_cached(self, client: httpx.AsyncClient, sem: asyncio.Semaphore,
                          folder: str, key: int, url: str) -> Optional[Image.Image]:
        path = os.path.join(folder, f"{key}.png")
        if os.path.exists(path):
            try:
                return Image.open(path).convert("RGBA")
            except Exception:  # noqa: BLE001
                pass
        async with sem:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return None
                data = resp.content
            except httpx.HTTPError:
                return None
        try:
            img = Image.open(io.BytesIO(data)).convert("RGBA")
        except Exception:  # noqa: BLE001
            return None
        try:
            img.save(path)
        except Exception:  # noqa: BLE001
            pass
        return img

    # ----------------------------- 绘制 -----------------------------
    def _draw(self, player: MaimaiPlayer, bests: MaimaiBests,
              jackets: dict[int, Image.Image], avatar: Optional[Image.Image],
              plate: Optional[Image.Image]) -> bytes:
        base = self._sprite(self.theme, "b50.png")
        canvas = base.copy().convert("RGBA") if base else Image.new(
            "RGBA", (1400, 1600), (240, 240, 250, 255))

        self._draw_header(canvas, player, bests, avatar, plate)
        self._whiledraw(canvas, jackets, bests.standard, B35_ORIGIN)
        self._whiledraw(canvas, jackets, bests.dx, B15_ORIGIN)

        buf = io.BytesIO()
        canvas.convert("RGB").save(buf, format="PNG")
        return buf.getvalue()

    def _draw_header(self, canvas: Image.Image, player: MaimaiPlayer,
                     bests: MaimaiBests, avatar: Optional[Image.Image],
                     plate: Optional[Image.Image]) -> None:
        # 坐标沿用 maimaiDX 官方布局：姓名框 + 头像 + rating框 + 阶级 + 段位 + 称号
        draw = ImageDraw.Draw(canvas)
        # LOGO
        self._paste(canvas, self._sprite(self.theme, "logo.png"), 14, 60, 249, 120)
        # 姓名框（玩家自定义姓名框 or 默认板）
        plate_img = plate or self._sprite("UI_Plate_550101.png")
        self._paste(canvas, plate_img, 300, 60, 800, 130)
        # 头像（玩家头像 or 默认头像）
        av = avatar or self._sprite("UI_Icon_509506.png")
        self._paste(canvas, av, 305, 65, 120, 120)
        # DX RATING：官方分级框（金/银/彩虹）+ 金色数字贴图
        rating = player.rating or bests.total
        self._paste(canvas, self._sprite(self.theme, self._ra_frame(rating)), 435, 72, 186, 35)
        for n, ch in enumerate(f"{min(rating, 99999):05d}"):
            self._paste(canvas, self._sprite(f"UI_NUM_Drating_{ch}.png"),
                        520 + 15 * n, 80, 17, 20)
        # 阶级徽章
        self._paste(canvas, self._sprite(f"UI_FBR_Class_{player.class_rank:02d}.png"),
                    620, 60, 90, 54)
        # 段位牌（编号有跳档：>10 时 +1）
        cr = player.course_rank
        dnum = f"{cr if cr <= 10 else cr + 1:02d}"
        self._paste(canvas, self._sprite(f"UI_DNM_DaniPlate_{dnum}.png"), 625, 120, 80, 32)
        # 名字条 + 名字
        self._paste(canvas, self._sprite("Name.png"), 435, 118, 200, 30)
        draw.text((452, 133), player.name or "(未知)", font=self._han(22),
                  fill=(0, 0, 0), anchor="lm")
        # 称号牌（颜色缺图则退回 Rainbow）+ 称号文字
        color = player.trophy_color or "Rainbow"
        shougou = (self._sprite(f"UI_CMN_Shougou_{color}.png")
                   or self._sprite("UI_CMN_Shougou_Rainbow.png"))
        self._paste(canvas, shougou, 435, 160, 270, 27)
        title = player.trophy_name or (
            f"B35 {bests.standard_total} + B15 {bests.dx_total} = {bests.total}")
        draw.text((570, 173), self._fit(draw, title, self._han(14), 250),
                  font=self._han(14), fill=(0, 0, 0), anchor="mm")
        # B35/B15 合计（有称号时另放右侧，兼顾观感）
        if player.trophy_name:
            info = f"B35 {bests.standard_total}  +  B15 {bests.dx_total}  =  {bests.total}"
            draw.text((726, 173), info, font=self._torus(20), fill=(60, 54, 78),
                      anchor="lm", stroke_width=3, stroke_fill=(255, 255, 255))

    @staticmethod
    def _ra_frame(rating: int) -> str:
        """按 rating 选官方分级框（沿用 maimaiDX 阈值）。≥15000 为彩虹框 11。"""
        for limit, num in (
            (1000, "01"), (2000, "02"), (4000, "03"), (7000, "04"), (10000, "05"),
            (12000, "06"), (13000, "07"), (14000, "08"), (14500, "09"), (15000, "10"),
        ):
            if rating < limit:
                return f"UI_CMN_DXRating_{num}.png"
        return "UI_CMN_DXRating_11.png"

    def _whiledraw(self, canvas: Image.Image, jackets: dict[int, Image.Image],
                   scores: list[MaimaiScore], origin: tuple[int, int]) -> None:
        draw = ImageDraw.Draw(canvas)
        ox, oy = origin
        for i, sc in enumerate(scores):
            row, col = divmod(i, COLS)
            x = ox + col * COL_DX
            y = oy + row * ROW_DY
            self._draw_card(canvas, draw, x, y, i + 1, sc, jackets.get(sc.song_id))

    def _draw_card(self, canvas: Image.Image, draw: ImageDraw.ImageDraw,
                   x: int, y: int, index: int, sc: MaimaiScore,
                   jacket: Optional[Image.Image]) -> None:
        di = sc.level_index if 0 <= sc.level_index < 5 else 3
        # 卡底
        self._paste(canvas, self._sprite(f"{DIFF_FILE[di]}.png"), x, y, 264, 109)
        # 曲绘
        if jacket is not None:
            canvas.paste(jacket.convert("RGB").resize((75, 75), Image.LANCZOS), (x + 12, y + 12))
        # 类型 SD / DX
        type_file = "DX.png" if sc.song_type == "dx" else "SD.png"
        self._paste(canvas, self._sprite(type_file), x + 51, y + 91, 37, 14)
        # 评级章
        code = RANK_CODE.get(sc.rate)
        if code:
            self._paste(canvas, self._sprite(self.theme, f"UI_TTR_Rank_{code}.png"),
                        x + 92, y + 78, 63, 28)
        # FC / FS
        if sc.fc in FC_CODE:
            self._paste(canvas, self._sprite(f"UI_MSS_MBase_Icon_{FC_CODE[sc.fc]}.png"),
                        x + 154, y + 77, 34, 34)
        if sc.fs in FS_CODE:
            self._paste(canvas, self._sprite(f"UI_MSS_MBase_Icon_{FS_CODE[sc.fs]}.png"),
                        x + 185, y + 77, 34, 34)
        # DX 星
        if 1 <= sc.dx_star <= 5:
            self._paste(canvas, self._sprite(f"status_dxstar_{sc.dx_star}.png"),
                        x + 217, y + 80, 30, 26)
        # 文本（坐标沿用 maimaiDX：标题在分隔线上方，定数行在评级章行上方）
        white = (255, 255, 255)
        stroke = (70, 66, 84)
        draw.text((x + 26, y + 98), str(sc.song_id), font=self._torus(13),
                  fill=white, anchor="mm", stroke_width=2, stroke_fill=(80, 80, 90))
        title = self._fit(draw, sc.song_name, self._han(16), 163)
        draw.text((x + 93, y + 15), title, font=self._han(16), fill=white, anchor="lm",
                  stroke_width=1, stroke_fill=stroke)
        draw.text((x + 93, y + 40), f"{sc.achievements:.4f}%", font=self._torus(29),
                  fill=white, anchor="lm", stroke_width=1, stroke_fill=stroke)
        # 定数 → rating。Torus 没有 → 字形（会变豆腐块），箭头改用有该字形的圆体
        self._draw_segments(draw, x + 93, y + 64, [
            (f"{sc.display_level} ", self._torus(15)),
            ("→", self._han(15)),
            (f" {sc.rating_int}", self._torus(15)),
        ], fill=white, stroke=stroke)

    # ------------------------------ 工具 ------------------------------
    @staticmethod
    def _draw_segments(draw: ImageDraw.ImageDraw, x: int, y: int,
                       segments: list, *, fill, stroke) -> None:
        """左对齐依次画多段文字（每段可用不同字体），用于混排缺字的箭头。"""
        cx = x
        for text, font in segments:
            draw.text((cx, y), text, font=font, fill=fill, anchor="lm",
                      stroke_width=1, stroke_fill=stroke)
            cx += draw.textlength(text, font=font)

    @staticmethod
    def _round_mask(size: int, radius: int) -> Image.Image:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size, size], radius=radius, fill=255)
        return mask

    @staticmethod
    def _fit(draw: ImageDraw.ImageDraw, text: str,
             font: ImageFont.FreeTypeFont, max_w: float) -> str:
        if draw.textlength(text, font=font) <= max_w:
            return text
        ell = "…"
        s = text
        while s and draw.textlength(s + ell, font=font) > max_w:
            s = s[:-1]
        return (s + ell) if s else ell
