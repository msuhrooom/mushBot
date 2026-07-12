"""maimai DX 查分服务 —— 对接落雪咖啡屋（LXNS）开发者 API。

这是什么
--------
让 Discord 用户把自己绑定到一个舞萌 DX 好友码，然后用好友码去 LXNS 拉玩家信息和
Best 50 成绩。分两块：

    - LxnsClient            : 薄薄一层 httpx 客户端，只管发请求 + 解析 {success,data}
    - MaimaiBindingRepository: 存「Discord 用户 -> 好友码」，MongoDB / 内存双模式
    - MaimaiService         : 把上面两者黏起来给 cog 用

鉴权
----
用**开发者 API**（请求头 Authorization: <开发者密钥>），因为要用好友码访问任意玩家。
密钥在 config.maimai_lxns_token（环境变量 MAIMAI_LXNS_TOKEN）。需要在 LXNS 开发者
面板开启 allow_third_party_fetch_player / allow_third_party_fetch_scores 权限。

存储
----
MongoDB collection: maimai_bindings，唯一键 user_id。没有 MongoDB 时退化为内存字典
（重启清空）。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

logger = logging.getLogger("maimai")

API_BASE = "https://maimai.lxns.net/api/v0"
# 曲绘 CDN：/jacket/{song_id}.png（song_id 不超过 1 万，标准/DX 谱面共用同一 id）
ASSET_BASE = "https://assets2.lxns.net/maimai"

# 难度序号 -> 名称（LevelIndex 枚举）
LEVEL_NAMES = ("BASIC", "ADVANCED", "EXPERT", "MASTER", "Re:MASTER")


class LxnsApiError(Exception):
    """LXNS API 返回失败（非 2xx，或 success=false）。带上人类可读原因。"""

    def __init__(self, message: str, *, code: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class MaimaiScore:
    """一条 Best 成绩（只保留渲染 B50 要用的字段）。"""

    song_id: int
    song_name: str
    level: str            # 难度标级，如 "14+"
    level_index: int      # 0..4
    achievements: float   # 达成率，如 100.7035
    fc: Optional[str]     # app/ap/fcp/fc/None
    fs: Optional[str]     # fsdp/fsd/fsp/fs/sync/None
    dx_score: int
    dx_star: int          # DX 星级 0-5
    dx_rating: float      # DX Rating（计算时向下取整）
    rate: str             # sssp/sss/ssp/... 评级
    song_type: str        # standard/dx/utage
    level_value: float = 0.0   # 谱面定数（如 14.7），bests 接口不带，查分时从曲库补

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "MaimaiScore":
        return cls(
            song_id=int(doc.get("id", 0)),
            song_name=doc.get("song_name", "") or "",
            level=doc.get("level", "") or "",
            level_index=int(doc.get("level_index", 0) or 0),
            achievements=float(doc.get("achievements", 0.0) or 0.0),
            fc=doc.get("fc"),
            fs=doc.get("fs"),
            dx_score=int(doc.get("dx_score", 0) or 0),
            dx_star=int(doc.get("dx_star", 0) or 0),
            dx_rating=float(doc.get("dx_rating", 0.0) or 0.0),
            rate=(doc.get("rate", "") or "").lower(),
            song_type=(doc.get("type", "standard") or "standard").lower(),
        )

    @property
    def rating_int(self) -> int:
        """DX Rating 向下取整。"""
        return int(self.dx_rating)

    @property
    def display_level(self) -> str:
        """优先显示定数（14.7），拿不到就退回难度档（14+）。"""
        if self.level_value > 0:
            return f"{self.level_value:.1f}"
        return self.level


@dataclass
class MaimaiPlayer:
    """玩家基本信息（B50 头部展示用）。"""

    name: str
    rating: int
    friend_code: int
    course_rank: int = 0   # 段位 ID
    class_rank: int = 0    # 阶级 ID
    icon_id: int = 0       # 头像 ID（拼 CDN /icon/{id}.png）
    plate_id: int = 0      # 姓名框 ID（拼 CDN /plate/{id}.png）
    trophy_name: str = ""  # 称号文字
    trophy_color: str = "" # 称号颜色 Normal/Bronze/Silver/Gold/Rainbow

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "MaimaiPlayer":
        icon = doc.get("icon") or {}
        plate = doc.get("name_plate") or {}
        trophy = doc.get("trophy") or {}
        return cls(
            name=doc.get("name", "") or "",
            rating=int(doc.get("rating", 0) or 0),
            friend_code=int(doc.get("friend_code", 0) or 0),
            course_rank=int(doc.get("course_rank", 0) or 0),
            class_rank=int(doc.get("class_rank", 0) or 0),
            icon_id=int(icon.get("id", 0) or 0) if isinstance(icon, dict) else 0,
            plate_id=int(plate.get("id", 0) or 0) if isinstance(plate, dict) else 0,
            trophy_name=(trophy.get("name", "") or "") if isinstance(trophy, dict) else "",
            trophy_color=(trophy.get("color", "") or "") if isinstance(trophy, dict) else "",
        )


@dataclass
class MaimaiBests:
    """一份 Best 50：B35（旧版本）+ B15（现版本）。"""

    standard_total: int          # B35 总分
    dx_total: int                # B15 总分
    standard: list[MaimaiScore] = field(default_factory=list)  # B35
    dx: list[MaimaiScore] = field(default_factory=list)        # B15

    @property
    def total(self) -> int:
        return self.standard_total + self.dx_total

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "MaimaiBests":
        return cls(
            standard_total=int(doc.get("standard_total", 0) or 0),
            dx_total=int(doc.get("dx_total", 0) or 0),
            standard=[MaimaiScore.from_doc(s) for s in (doc.get("standard") or [])],
            dx=[MaimaiScore.from_doc(s) for s in (doc.get("dx") or [])],
        )


# ---------------------------------------------------------------------------
# API 客户端
# ---------------------------------------------------------------------------

class LxnsClient:
    """LXNS 开发者 API 薄客户端。所有请求带 Authorization 头。"""

    def __init__(self, token: str, *, timeout: float = 15.0) -> None:
        self.token = token
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.token)

    async def _get(self, path: str) -> dict[str, Any]:
        headers = {"Authorization": self.token}
        url = f"{API_BASE}{path}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise LxnsApiError(f"网络请求失败：{type(exc).__name__}") from exc

        # 错误响应体形如 {"success": false, "code": 400, "message": "..."}
        try:
            payload = resp.json()
        except ValueError:
            payload = {}

        if resp.status_code != 200 or not payload.get("success", False):
            message = payload.get("message") or _default_error_message(resp.status_code)
            raise LxnsApiError(message, code=resp.status_code)

        return payload.get("data") or {}

    async def get_player(self, friend_code: int) -> MaimaiPlayer:
        """GET /maimai/player/{friend_code}"""
        data = await self._get(f"/maimai/player/{friend_code}")
        return MaimaiPlayer.from_doc(data)

    async def get_bests(self, friend_code: int) -> MaimaiBests:
        """GET /maimai/player/{friend_code}/bests"""
        data = await self._get(f"/maimai/player/{friend_code}/bests")
        return MaimaiBests.from_doc(data)

    async def get_song_level_map(self) -> dict[tuple[int, str, int], float]:
        """公共曲库 -> {(曲目id, 谱面类型, 难度): 定数}。用于给成绩补定数。"""
        url = f"{API_BASE}/maimai/song/list"
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url)  # 公共接口，不需要鉴权
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LxnsApiError(f"曲库拉取失败：{type(exc).__name__}") from exc
        songs = (payload.get("data") or payload).get("songs") or []
        result: dict[tuple[int, str, int], float] = {}
        for song in songs:
            sid = song.get("id")
            diffs = song.get("difficulties") or {}
            for song_type in ("standard", "dx"):
                for d in diffs.get(song_type) or []:
                    lv = d.get("level_value")
                    if sid is not None and lv is not None:
                        result[(int(sid), song_type, int(d.get("difficulty", 0)))] = float(lv)
        return result


def _default_error_message(code: int) -> str:
    return {
        400: "请求参数错误（好友码可能不对）",
        401: "鉴权失败：开发者密钥错误或过期",
        403: "权限不足：该玩家未授权第三方访问，或密钥没开对应权限",
        404: "查不到这个玩家（好友码不存在，或还没在查分器同步过数据）",
        429: "请求太频繁，稍后再试",
        500: "查分器服务器开小差了，稍后再试",
    }.get(code, f"请求失败（HTTP {code}）")


# ---------------------------------------------------------------------------
# 绑定仓库
# ---------------------------------------------------------------------------

class MaimaiBindingRepository:
    """存 Discord 用户 -> 好友码。MongoDB / 内存双模式，唯一键 user_id。"""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: dict[int, int] = {}

    @property
    def _enabled(self) -> bool:
        return self.mongo is not None and getattr(self.mongo, "enabled", False)

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.maimai_bindings.create_index("user_id", unique=True)

    async def get(self, user_id: int) -> Optional[int]:
        if self._enabled:
            doc = await self.mongo.db.maimai_bindings.find_one({"user_id": str(user_id)})
            if not doc:
                return None
            try:
                return int(doc.get("friend_code"))
            except (TypeError, ValueError):
                return None
        return self._memory.get(user_id)

    async def set(self, user_id: int, friend_code: int) -> None:
        if self._enabled:
            await self.mongo.db.maimai_bindings.replace_one(
                {"user_id": str(user_id)},
                {"user_id": str(user_id), "friend_code": str(friend_code)},
                upsert=True,
            )
        else:
            self._memory[user_id] = friend_code

    async def delete(self, user_id: int) -> bool:
        if self._enabled:
            res = await self.mongo.db.maimai_bindings.delete_one({"user_id": str(user_id)})
            return res.deleted_count > 0
        return self._memory.pop(user_id, None) is not None


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------

class MaimaiService:
    """把 LXNS 客户端和绑定仓库黏起来给 cog 用。"""

    _SONG_MAP_TTL = 6 * 3600.0   # 曲库定数缓存 6 小时

    def __init__(self, client: LxnsClient, repository: MaimaiBindingRepository) -> None:
        self.client = client
        self.repository = repository
        self._song_map: Optional[dict[tuple[int, str, int], float]] = None
        self._song_map_ts: float = 0.0

    @property
    def configured(self) -> bool:
        return self.client.configured

    async def bind(self, user_id: int, friend_code: int) -> MaimaiPlayer:
        """校验好友码（拉一次玩家信息），成功才写入绑定。"""
        player = await self.client.get_player(friend_code)
        await self.repository.set(user_id, friend_code)
        return player

    async def unbind(self, user_id: int) -> bool:
        return await self.repository.delete(user_id)

    async def get_friend_code(self, user_id: int) -> Optional[int]:
        return await self.repository.get(user_id)

    async def fetch_b50(
        self, friend_code: int
    ) -> tuple[MaimaiPlayer, MaimaiBests]:
        """一次拿玩家信息 + Best 50，并给每条成绩补上谱面定数。"""
        player = await self.client.get_player(friend_code)
        bests = await self.client.get_bests(friend_code)
        await self._annotate_levels(bests)
        return player, bests

    async def _annotate_levels(self, bests: MaimaiBests) -> None:
        """从曲库把定数填进每条成绩；拉不到就算了（退回难度档显示）。"""
        song_map = await self._get_song_map()
        if not song_map:
            return
        for score in (*bests.standard, *bests.dx):
            lv = song_map.get((score.song_id, score.song_type, score.level_index))
            if lv is not None:
                score.level_value = lv

    async def _get_song_map(self) -> dict[tuple[int, str, int], float]:
        now = time.monotonic()
        if self._song_map is not None and now - self._song_map_ts < self._SONG_MAP_TTL:
            return self._song_map
        try:
            self._song_map = await self.client.get_song_level_map()
            self._song_map_ts = now
        except LxnsApiError as exc:
            logger.warning("maimai 曲库定数拉取失败，本次退回难度档：%s", exc)
            if self._song_map is None:
                self._song_map = {}
        return self._song_map
