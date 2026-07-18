"""ONGEKI b110 查分服务 —— 对接自建的 b110 渲染服务。

分两块：
    - OngekiBindingRepository : 存「Discord 用户 -> ONGEKI uid」，MongoDB / 内存双模式
    - OngekiService           : 调渲染服务校验 uid、拉 b110 成绩图

渲染服务（ongeki-web-ui/b110-server.ts，跑在 VPS 上）暴露：
    GET /player/{uid}      -> {"name","rating"}   校验 + 取名（rating 是千分之一整数）
    GET /b110/{uid}.png    -> b110 成绩图 PNG
地址由 config.ongeki_b110_api（环境变量 ONGEKI_B110_API）给。

注意：这里的 uid 是游戏内部用户 ID，不是好友码。

存储
----
MongoDB collection: ongeki_bindings，唯一键 user_id。没有 MongoDB 时退化为内存字典。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import httpx

logger = logging.getLogger("ongeki")


class OngekiApiError(Exception):
    """渲染/查分服务返回失败，带上人类可读原因。"""

    def __init__(self, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class OngekiPlayer:
    name: str
    rating: float  # 如 19.522

    @property
    def rating_str(self) -> str:
        return f"{self.rating:.3f}"


class OngekiBindingRepository:
    """存 Discord 用户 -> ONGEKI uid。MongoDB / 内存双模式，唯一键 user_id。"""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: dict[int, int] = {}

    @property
    def _enabled(self) -> bool:
        return self.mongo is not None and getattr(self.mongo, "enabled", False)

    async def setup_indexes(self) -> None:
        if self._enabled:
            await self.mongo.db.ongeki_bindings.create_index("user_id", unique=True)

    async def get(self, user_id: int) -> Optional[int]:
        if self._enabled:
            doc = await self.mongo.db.ongeki_bindings.find_one({"user_id": str(user_id)})
            if not doc:
                return None
            try:
                return int(doc.get("uid"))
            except (TypeError, ValueError):
                return None
        return self._memory.get(user_id)

    async def set(self, user_id: int, uid: int) -> None:
        if self._enabled:
            await self.mongo.db.ongeki_bindings.replace_one(
                {"user_id": str(user_id)},
                {"user_id": str(user_id), "uid": str(uid)},
                upsert=True,
            )
        else:
            self._memory[user_id] = uid

    async def delete(self, user_id: int) -> bool:
        if self._enabled:
            res = await self.mongo.db.ongeki_bindings.delete_one({"user_id": str(user_id)})
            return res.deleted_count > 0
        return self._memory.pop(user_id, None) is not None


class OngekiService:
    """把绑定仓库 + 渲染服务黏起来给 cog 用。"""

    def __init__(self, *, api_base: str, repository: OngekiBindingRepository, timeout: float = 45.0) -> None:
        self.api_base = (api_base or "").rstrip("/")
        self.repository = repository
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_base)

    async def setup(self) -> None:
        await self.repository.setup_indexes()

    async def _get(self, path: str) -> httpx.Response:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.get(f"{self.api_base}{path}")

    async def fetch_player(self, uid: int) -> OngekiPlayer:
        """校验 uid + 取名。查无此人抛 OngekiApiError(status=404)。"""
        try:
            resp = await self._get(f"/player/{uid}")
        except httpx.HTTPError as exc:
            raise OngekiApiError(f"连不上查分服务：{exc}") from exc
        if resp.status_code == 404:
            raise OngekiApiError("查无此 UID（玩家不存在或没数据）。", status=404)
        if resp.status_code >= 400:
            raise OngekiApiError(f"查分服务返回 {resp.status_code}", status=resp.status_code)
        data = resp.json()
        return OngekiPlayer(name=str(data.get("name", "")), rating=int(data.get("rating", 0)) / 1000)

    async def bind(self, user_id: int, uid: int) -> OngekiPlayer:
        player = await self.fetch_player(uid)  # 先校验
        await self.repository.set(user_id, uid)
        return player

    async def unbind(self, user_id: int) -> bool:
        return await self.repository.delete(user_id)

    async def get_uid(self, user_id: int) -> Optional[int]:
        return await self.repository.get(user_id)

    async def fetch_b110_png(self, uid: int) -> bytes:
        try:
            resp = await self._get(f"/b110/{uid}.png")
        except httpx.HTTPError as exc:
            raise OngekiApiError(f"连不上查分服务：{exc}") from exc
        if resp.status_code == 404:
            raise OngekiApiError("查无此 UID 或还没成绩。", status=404)
        if resp.status_code >= 400:
            raise OngekiApiError(f"出图失败（服务返回 {resp.status_code}）", status=resp.status_code)
        return resp.content
