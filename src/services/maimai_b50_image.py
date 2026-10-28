"""用 Pillow 把 Best 50 渲染成一张成绩卡大图。

风格
----
借鉴社区经典的官方风 B50（mai-bot / miku BOT 那套）：**整张卡片按难度上色**、浅色
柔和底、达成率大字、定数→rating、评级/FC/FS 徽章、曲目 ID 角标。区别是官方那套用
的是现成 PNG 素材包（斜体评级章、彩虹 rating 底板、段位图标、背景插画），本模块**不
依赖任何外部素材**，全部用 ImageDraw 画；曲绘从 LXNS 的 CDN（assets2.lxns.net）拉，
落地缓存到 data/maimai/jackets/。

用法
----
    renderer = B50Renderer(cache_dir="data/maimai", font_path="")
    png_bytes = await renderer.render(player, bests)

render() 里先并发把所有曲绘下载好，再把同步的 PIL 绘制丢到线程里跑（避免阻塞事件
循环），最后返回 PNG bytes。
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
from typing import Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

from services.maimai_service import (
    ASSET_BASE,
    LEVEL_NAMES,
    MaimaiBests,
    MaimaiPlayer,
    MaimaiScore,
)

logger = logging.getLogger("maimai")

# ------------------------------ 布局常量 ------------------------------
COLS = 5
MARGIN = 32
CARD_W = 330
CARD_H = 128
CARD_GAP = 16
JACKET = 96
HEADER_H = 156
LABEL_H = 46
SECTION_GAP = 24

GRID_W = COLS * CARD_W + (COLS - 1) * CARD_GAP
CANVAS_W = MARGIN * 2 + GRID_W

# ------------------------------ 配色（浅色主题）------------------------------
BG_TOP = (244, 240, 255)      # 背景渐变顶（淡紫）
BG_BOTTOM = (255, 236, 246)   # 背景渐变底（淡粉）
INK = (54, 52, 70)            # 深色文字
INK_SOFT = (120, 118, 140)    # 次要深色文字
WHITE = (255, 255, 255)
PANEL = (255, 255, 255)       # 头部/面板白底

# 难度整卡底色（BASIC/ADVANCED/EXPERT/MASTER/Re:MASTER），index 对齐 level_index
DIFF_CARD = [
    (110, 190, 92),    # BASIC 绿
    (232, 178, 52),    # ADVANCED 黄
    (232, 96, 118),    # EXPERT 红粉
    (150, 100, 210),   # MASTER 紫
    (206, 178, 238),   # Re:MASTER 浅紫
]

# 评级 -> 显示文字 + 章颜色（近似官方：金/银/铜/红）
RATE_DISPLAY = {
    "sssp": "SSS+", "sss": "SSS", "ssp": "SS+", "ss": "SS",
    "sp": "S+", "s": "S", "aaa": "AAA", "aa": "AA", "a": "A",
    "bbb": "BBB", "bb": "BB", "b": "B", "c": "C", "d": "D",
}
FC_DISPLAY = {"app": "AP+", "ap": "AP", "fcp": "FC+", "fc": "FC"}
FS_DISPLAY = {"fsdp": "FDX+", "fsd": "FDX", "fsp": "FS+", "fs": "FS", "sync": "SYNC"}

# 徽章底板：渐变（顶色, 底色）。评级章用它，SSS+ 特殊走彩虹。
PLATE = {
    "rainbow": None,  # 特判
    "gold": ((255, 231, 140), (228, 172, 44)),
    "silver": ((246, 248, 252), (184, 192, 208)),
    "bronze": ((252, 198, 130), (220, 140, 52)),
    "red": ((246, 152, 152), (212, 72, 74)),
    "gray": ((216, 220, 230), (176, 182, 198)),
    "green": ((150, 226, 152), (74, 182, 108)),   # FC 系
    "blue": ((150, 198, 242), (92, 156, 220)),    # FS
    "purple": ((202, 162, 242), (150, 94, 214)),  # FDX 系
}
RATE_KIND = {
    "sssp": "rainbow", "sss": "gold",
    "ssp": "silver", "ss": "silver",
    "sp": "bronze", "s": "bronze",
    "aaa": "red", "aa": "red", "a": "red",
}


def _fs_kind(fs: str) -> str:
    if fs in ("fsdp", "fsd"):
        return "purple"
    if fs == "sync":
        return "gray"
    return "blue"

# 生图用字体候选（按序探测，第一个存在的就用）
_FONT_CANDIDATES = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def _text_on(color: tuple[int, int, int]) -> tuple[int, int, int]:
    """按底色亮度选黑/白字，保证对比度。"""
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    return (36, 34, 48) if lum > 150 else WHITE


class B50Renderer:
    def __init__(self, *, cache_dir: str = "data/maimai", font_path: str = "") -> None:
        self.jacket_dir = os.path.join(cache_dir, "jackets")
        os.makedirs(self.jacket_dir, exist_ok=True)
        self._font_path = self._resolve_font(font_path)
        self._font_cache: dict[int, ImageFont.FreeTypeFont] = {}

    # ----------------------------- 字体 -----------------------------
    @staticmethod
    def _resolve_font(preferred: str) -> Optional[str]:
        candidates = [preferred] if preferred else []
        candidates += _FONT_CANDIDATES
        for path in candidates:
            if path and os.path.exists(path):
                return path
        logger.warning("maimai B50: 没找到 CJK 字体，日文/中文曲名会显示成方块。"
                       "可用 MAIMAI_FONT_PATH 指定字体。")
        return None

    def _font(self, size: int) -> ImageFont.FreeTypeFont:
        if size not in self._font_cache:
            if self._font_path:
                self._font_cache[size] = ImageFont.truetype(self._font_path, size)
            else:
                self._font_cache[size] = ImageFont.load_default()
        return self._font_cache[size]

    # --------------------------- 对外入口 ---------------------------
    async def render(self, player: MaimaiPlayer, bests: MaimaiBests) -> bytes:
        scores = bests.standard + bests.dx
        song_ids = {s.song_id for s in scores if s.song_id}
        jackets = await self._download_jackets(song_ids)
        # PIL 绘制是同步 CPU 活，丢到线程里别阻塞事件循环
        return await asyncio.to_thread(self._draw, player, bests, jackets)

    # --------------------------- 曲绘下载 ---------------------------
    async def _download_jackets(self, song_ids: set[int]) -> dict[int, Image.Image]:
        result: dict[int, Image.Image] = {}
        sem = asyncio.Semaphore(8)

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            async def one(sid: int) -> None:
                img = await self._get_jacket(client, sem, sid)
                if img is not None:
                    result[sid] = img

            await asyncio.gather(*(one(sid) for sid in song_ids))
        return result

    async def _get_jacket(
        self, client: httpx.AsyncClient, sem: asyncio.Semaphore, song_id: int
    ) -> Optional[Image.Image]:
        path = os.path.join(self.jacket_dir, f"{song_id}.png")
        if os.path.exists(path):
            try:
                return Image.open(path).convert("RGB")
            except Exception:  # noqa: BLE001 - 缓存坏了就重新下
                pass
        async with sem:
            try:
                resp = await client.get(f"{ASSET_BASE}/jacket/{song_id}.png")
                if resp.status_code != 200:
                    return None
                data = resp.content
            except httpx.HTTPError:
                return None
        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:  # noqa: BLE001
            return None
        try:
            img.save(path)
        except Exception:  # noqa: BLE001 - 缓存写失败无所谓
            pass
        return img

    # ----------------------------- 绘制 -----------------------------
    def _draw(
        self,
        player: MaimaiPlayer,
        bests: MaimaiBests,
        jackets: dict[int, Image.Image],
    ) -> bytes:
        old_rows = (len(bests.standard) + COLS - 1) // COLS or 1
        new_rows = (len(bests.dx) + COLS - 1) // COLS or 1
        old_block_h = old_rows * CARD_H + (old_rows - 1) * CARD_GAP
        new_block_h = new_rows * CARD_H + (new_rows - 1) * CARD_GAP

        canvas_h = (
            MARGIN + HEADER_H + LABEL_H + old_block_h
            + SECTION_GAP + LABEL_H + new_block_h + MARGIN
        )
        img = self._bg_gradient(CANVAS_W, canvas_h)
        draw = ImageDraw.Draw(img)

        self._draw_header(img, draw, player, bests)

        y = MARGIN + HEADER_H
        y = self._draw_section(
            img, draw, y,
            "Best 35", "旧版本", bests.standard_total,
            bests.standard, jackets,
        )
        y += SECTION_GAP
        self._draw_section(
            img, draw, y,
            "Best 15", "现版本", bests.dx_total,
            bests.dx, jackets,
        )

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    @staticmethod
    def _bg_gradient(w: int, h: int) -> Image.Image:
        col = Image.new("RGB", (1, h))
        px = col.load()
        for yy in range(h):
            t = yy / max(1, h - 1)
            px[0, yy] = tuple(
                int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3)
            )
        return col.resize((w, h))

    def _draw_header(
        self,
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        player: MaimaiPlayer,
        bests: MaimaiBests,
    ) -> None:
        x0, y0 = MARGIN, MARGIN
        x1, y1 = CANVAS_W - MARGIN, MARGIN + HEADER_H - 12
        draw.rounded_rectangle([x0, y0, x1, y1], radius=20, fill=PANEL)
        pad = 28
        # 玩家名
        draw.text((x0 + pad, y0 + 28), player.name or "(未知)",
                  font=self._font(42), fill=INK)
        # DX RATING 药丸
        rating = player.rating or bests.total
        self._rating_pill(draw, x0 + pad, y0 + 92, rating)
        # 右侧标题 + B35/B15 拆分
        title = "maimai DX  Best 50"
        tw = draw.textlength(title, font=self._font(26))
        draw.text((x1 - pad - tw, y0 + 32), title, font=self._font(26), fill=INK)
        info = f"B35 {bests.standard_total}   +   B15 {bests.dx_total}   =   {bests.total}"
        iw = draw.textlength(info, font=self._font(24))
        draw.text((x1 - pad - iw, y0 + 92), info, font=self._font(24), fill=INK_SOFT)

    def _rating_pill(self, draw: ImageDraw.ImageDraw, x: int, y: int, rating: int) -> None:
        label = "DX RATING"
        num = str(rating)
        lf, nf = self._font(20), self._font(34)
        lw = draw.textlength(label, font=lf)
        nw = draw.textlength(num, font=nf)
        w = int(lw + 20 + nw) + 36
        draw.rounded_rectangle([x, y, x + w, y + 46], radius=23, fill=(88, 74, 140))
        draw.text((x + 18, y + 13), label, font=lf, fill=(214, 206, 240))
        draw.text((x + 18 + lw + 20, y + 5), num, font=nf, fill=(255, 224, 130))

    def _draw_section(
        self,
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        y: int,
        title: str,
        version_label: str,
        total: int,
        scores: list[MaimaiScore],
        jackets: dict[int, Image.Image],
    ) -> int:
        # 小标题：Best 35 · 旧版本 · 10814
        lx = MARGIN + 6
        draw.text((lx, y + 8), title, font=self._font(28), fill=INK)
        sub = f"　·　{version_label}　·　{total}"
        draw.text((lx + draw.textlength(title, font=self._font(28)), y + 14),
                  sub, font=self._font(22), fill=INK_SOFT)
        y += LABEL_H
        if not scores:
            draw.text((MARGIN + 8, y + 26), "— 暂无成绩（查分器未缓存该版本数据）—",
                      font=self._font(22), fill=INK_SOFT)
            return y + CARD_H
        for i, score in enumerate(scores):
            row, col = divmod(i, COLS)
            cx = MARGIN + col * (CARD_W + CARD_GAP)
            cy = y + row * (CARD_H + CARD_GAP)
            self._draw_card(img, draw, cx, cy, i + 1, score, jackets.get(score.song_id))
        rows = (len(scores) + COLS - 1) // COLS or 1
        return y + rows * CARD_H + (rows - 1) * CARD_GAP

    def _draw_card(
        self,
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        x: int,
        y: int,
        index: int,
        score: MaimaiScore,
        jacket: Optional[Image.Image],
    ) -> None:
        diff = DIFF_CARD[score.level_index] if 0 <= score.level_index < 5 else DIFF_CARD[3]
        fg = _text_on(diff)
        soft = self._blend(diff, fg, 0.82)  # 卡内次要文字色（定数→rating），偏 fg 保证可读

        # 整卡按难度上色
        draw.rounded_rectangle([x, y, x + CARD_W, y + CARD_H], radius=14, fill=diff)

        # 曲绘（白描边）
        jx, jy = x + 14, y + (CARD_H - JACKET) // 2
        draw.rounded_rectangle([jx - 3, jy - 3, jx + JACKET + 3, jy + JACKET + 3],
                               radius=13, fill=WHITE)
        self._paste_jacket(img, jacket, jx, jy)
        # 序号（左上）+ 曲目 ID（左下），都描边
        draw.text((jx + 4, jy + 3), f"#{index}", font=self._font(15),
                  fill=WHITE, stroke_width=2, stroke_fill=(30, 30, 40))
        ids = str(score.song_id)
        draw.text((jx + 4, jy + JACKET - 20), ids, font=self._font(13),
                  fill=WHITE, stroke_width=2, stroke_fill=(30, 30, 40))
        # 谱面类型小标（DX / 标），贴在曲绘右上角
        tag, tcol = ("DX", (238, 148, 56)) if score.song_type == "dx" else ("标", (86, 166, 226))
        tf = self._font(13)
        tw = int(draw.textlength(tag, font=tf))
        draw.rounded_rectangle([jx + JACKET - tw - 9, jy + 3, jx + JACKET - 1, jy + 21],
                               radius=5, fill=tcol)
        draw.text((jx + JACKET - tw - 5, jy + 4), tag, font=tf, fill=WHITE)

        tx = jx + JACKET + 12
        right = x + CARD_W - 14
        # 标题
        title = self._fit_text(draw, score.song_name, self._font(22), right - tx)
        draw.text((tx, y + 12), title, font=self._font(22), fill=fg)
        # 达成率（左）+ 定数→rating（右对齐）。字号实测：22 号达成率 ~122px +
        # 14 号 rating ~68px ≈ 190px，落在文本区（~196px）内不重叠。
        draw.text((tx, y + 47), f"{score.achievements:.4f}%",
                  font=self._font(22), fill=fg)
        level = score.display_level or LEVEL_NAMES[score.level_index][:3]
        rt = f"{level}→{score.rating_int}"
        rt_w = draw.textlength(rt, font=self._font(14))
        draw.text((right - rt_w, y + 53), rt, font=self._font(14), fill=soft)
        # 评级章（渐变/彩虹底板）+ FC/FS
        badge_y = y + 88
        bx = self._plate(img, draw, tx, badge_y,
                         RATE_DISPLAY.get(score.rate, score.rate.upper() or "-"),
                         RATE_KIND.get(score.rate, "gray"))
        if score.fc in FC_DISPLAY:
            bx = self._plate(img, draw, bx + 6, badge_y, FC_DISPLAY[score.fc], "green")
        if score.fs in FS_DISPLAY:
            bx = self._plate(img, draw, bx + 6, badge_y, FS_DISPLAY[score.fs], _fs_kind(score.fs))

    @staticmethod
    def _blend(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
        return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))

    def _plate(
        self,
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        x: int,
        y: int,
        text: str,
        kind: str,
    ) -> int:
        """画一枚渐变（或彩虹）底板徽章，白字描边，返回右边界。"""
        font = self._font(15)
        h = 26
        w = int(draw.textlength(text, font=font)) + 16
        mask = self._round_alpha(w, h, 8)
        if kind == "rainbow":
            plate = self._rainbow(w, h)
        else:
            top, bot = PLATE.get(kind, PLATE["gray"])
            plate = self._v_gradient(w, h, top, bot)
        img.paste(plate, (x, y), mask)
        draw.text((x + 8, y + 4), text, font=font, fill=WHITE,
                  stroke_width=2, stroke_fill=(60, 54, 70))
        return x + w

    @staticmethod
    def _v_gradient(w: int, h: int, top: tuple[int, int, int],
                    bot: tuple[int, int, int]) -> Image.Image:
        col = Image.new("RGB", (1, h))
        px = col.load()
        for yy in range(h):
            t = yy / max(1, h - 1)
            px[0, yy] = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        return col.resize((w, h))

    @staticmethod
    def _rainbow(w: int, h: int) -> Image.Image:
        # 横向彩虹（红→紫），近似官方 SSS+ 底板
        stops = [(255, 94, 110), (255, 176, 74), (250, 224, 90),
                 (120, 216, 130), (110, 180, 240), (180, 130, 236)]
        row = Image.new("RGB", (w, 1))
        px = row.load()
        seg = (len(stops) - 1)
        for xx in range(w):
            t = xx / max(1, w - 1) * seg
            i = min(int(t), seg - 1)
            f = t - i
            a, b = stops[i], stops[i + 1]
            px[xx, 0] = tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))
        return row.resize((w, h))

    @staticmethod
    def _round_alpha(w: int, h: int, radius: int) -> Image.Image:
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
        return mask

    def _paste_jacket(
        self, img: Image.Image, jacket: Optional[Image.Image], x: int, y: int
    ) -> None:
        if jacket is None:
            ph = Image.new("RGB", (JACKET, JACKET), (224, 224, 232))
            img.paste(ph, (x, y), self._round_mask(10))
            return
        j = jacket.resize((JACKET, JACKET), Image.LANCZOS)
        img.paste(j, (x, y), self._round_mask(10))

    @staticmethod
    def _round_mask(radius: int) -> Image.Image:
        mask = Image.new("L", (JACKET, JACKET), 0)
        d = ImageDraw.Draw(mask)
        d.rounded_rectangle([0, 0, JACKET, JACKET], radius=radius, fill=255)
        return mask

    @staticmethod
    def _fit_text(
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont,
        max_w: float,
    ) -> str:
        if draw.textlength(text, font=font) <= max_w:
            return text
        ell = "…"
        s = text
        while s and draw.textlength(s + ell, font=font) > max_w:
            s = s[:-1]
        return (s + ell) if s else ell
