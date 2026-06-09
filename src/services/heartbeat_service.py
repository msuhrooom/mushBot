"""Heartbeat service — 让菇菇偶尔自发开口的"是否该说话"判断。

这是什么
--------
菇菇平时是被动的（有人说话才反应）。心跳让它每隔一阵自己看一眼某个频道：
冷场太久了就主动捡个话题、想起件旧事、或分享点新鲜事。**默认什么都不做**——
克制是第一原则。

职责拆分
--------
本模块只放"纯逻辑 + LLM 决策"（可单测、无 discord 依赖）：
    - is_quiet_now   : 现在是不是安静时段（本地 23:00–08:00），是则整轮跳过
    - is_lull        : 给定"最后人类消息 / 最后菇菇消息"的时间，判断是否冷场候选
    - decide         : 候选频道交给 LLM 决定"说还是不说、说什么"（强偏不说）

循环、拉频道历史、真正发送都在 cogs/heartbeat.py。

Phase 0（当前）
--------------
cog 跑空转：决策照常算，但只打日志（"我现在会在 #xx 说『…』"），一条都不真发，
先把"冷场窗口 / 频率 / 沉默率"调到体感舒服，再开 Phase 1 真发。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from services.llm_client import LLMClient

logger = logging.getLogger("heartbeat_service")

QUIET_START_HOUR = 23
QUIET_END_HOUR = 8

# 菇菇自发开口的三种模式（对应用户选的行为）
_MODES = ("revive", "recall", "news")


@dataclass
class HeartbeatDecision:
    """一次心跳决策的结果。"""
    speak: bool
    mode: str = ""        # revive(冷场救场) | recall(想起旧事) | news(分享时讯)
    message: str = ""     # 要说的话（一句）
    reason: str = ""      # 决策原因，写日志便于 debug


_HEARTBEAT_SYSTEM = """你是群聊机器人「菇菇」，一个真实的群友（不是助手）。\
现在某个频道已经冷场一会了，你在想：要不要自己主动说一句，把场子捡起来。

**默认什么都不说。** 只有当你真有一句自然、不尬的话可说时才开口——\
像真群友偶尔冒个泡，不是没话找话、更不是查岗。

可以开口的三种情形（选其一）：
- revive：抛个轻松的话题或问一句，把聊天捡起来
- recall：想起之前聊过的、或群里的梗/旧事，顺口提一嘴
- news：有相关的新鲜事可以分享（只有确实想得起具体的事才用）

下列情况一律不说（speak=false）：
- 没什么真正自然的话，硬聊会尬
- 刚冷场没多久、或话题已经聊完了该散
- 只想说句"在吗""大家在干嘛"这种空话

输出严格 JSON（不要多余文字）：
{
  "speak": true 或 false,
  "mode": "revive|recall|news",
  "message": "要说的那一句话，口语、简短、像随口一说，结尾可带『菇』或『～』",
  "reason": "你为什么这么决定（简短）"
}

speak=false 时其余字段留空。记住：拿不准就 false。"""


class HeartbeatService:
    def __init__(
        self,
        *,
        llm_client: Optional["LLMClient"] = None,
        bot_name: str = "菇菇",
        local_utc_offset: int = 8,
        lull_minutes: int = 60,
        active_within_hours: int = 12,
        self_quiet_hours: int = 2,
    ) -> None:
        self.llm_client = llm_client
        self.bot_name = bot_name
        self.local_utc_offset = local_utc_offset
        self.lull_minutes = lull_minutes
        self.active_within_hours = active_within_hours
        self.self_quiet_hours = self_quiet_hours

    # ------------------------------------------------------------------
    # 廉价判断（纯函数，无 LLM）
    # ------------------------------------------------------------------

    def is_quiet_now(self, now: Optional[datetime] = None) -> bool:
        """现在是否处于安静时段（本地 23:00–08:00），是则整轮心跳跳过。"""
        now = now or datetime.utcnow()
        hour = (now + timedelta(hours=self.local_utc_offset)).hour
        return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR

    def is_lull(
        self,
        *,
        now: datetime,
        last_human_at: Optional[datetime],
        last_bot_at: Optional[datetime],
    ) -> bool:
        """判断频道是否是"值得救一下的冷场"候选。

        条件全满足才算：
            1. 有过人类消息
            2. 已安静 ≥ lull_minutes（不是还在聊/刚聊完）
            3. 最后人类消息在 active_within_hours 内（不是没人来的鬼城）
            4. 菇菇近 self_quiet_hours 内没说过话（别刚说完又主动）
        """
        if last_human_at is None:
            return False
        human_age = now - last_human_at
        if human_age < timedelta(minutes=self.lull_minutes):
            return False
        if human_age > timedelta(hours=self.active_within_hours):
            return False
        if last_bot_at is not None and (now - last_bot_at) < timedelta(hours=self.self_quiet_hours):
            return False
        return True

    # ------------------------------------------------------------------
    # LLM 决策
    # ------------------------------------------------------------------

    async def decide(self, recent_lines: list[str]) -> HeartbeatDecision:
        """候选频道交给 LLM 决定说不说。无 LLM / 失败 / 拿不准 → 不说。"""
        if not self.llm_client or not self.llm_client.is_available:
            return HeartbeatDecision(speak=False, reason="no llm")
        if not recent_lines:
            return HeartbeatDecision(speak=False, reason="no recent context")

        chat_log = "\n".join(recent_lines[-15:])
        user_prompt = (
            f"频道最近的聊天（现在已经冷场一会了）：\n\n{chat_log}\n\n"
            "你要不要自发说一句？按格式输出 JSON。"
        )
        try:
            data = await self.llm_client.json_chat(
                [
                    {"role": "system", "content": _HEARTBEAT_SYSTEM},
                    {"role": "user", "content": user_prompt},
                ],
                schema_name="heartbeat",
                temperature=0.6,
                max_tokens=150,
                timeout=15.0,
            )
        except Exception as exc:
            logger.warning("[heartbeat] decide LLM failed, stay silent: %s", exc)
            return HeartbeatDecision(speak=False, reason=f"llm error: {exc}")

        if not data.get("speak"):
            return HeartbeatDecision(speak=False, reason=(data.get("reason") or "").strip())

        message = (data.get("message") or "").strip()
        if not message:
            return HeartbeatDecision(speak=False, reason="speak=true but empty message")

        mode = (data.get("mode") or "").strip().lower()
        if mode not in _MODES:
            mode = "revive"
        return HeartbeatDecision(
            speak=True, mode=mode, message=message,
            reason=(data.get("reason") or "").strip(),
        )
