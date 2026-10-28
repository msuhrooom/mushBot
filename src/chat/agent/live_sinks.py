"""Live brain side-effect sink — 把 brain 的工具调用落到真实服务。

brain 在 live 循环里调用 schedule_followup / remember 时，本 sink 负责把它们接到
真实服务：followup → FollowupService，remember → MemoryManager。每个返回一句简短
文本喂回模型作为 tool 结果。

不触达 Discord——reply / react 的发送仍由 cog 经 _claim_reply 完成，本 sink 只做
"写库 / 排程"这类非发送副作用。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("brain_sink")


class LiveBrainSink:
    """实现 BrainSink 协议（schedule_followup / remember）。"""

    def __init__(self, *, followup_service=None, memory_manager=None, followup_enabled: bool = True) -> None:
        self.followup_service = followup_service
        self.memory_manager = memory_manager
        self.followup_enabled = followup_enabled

    async def schedule_followup(self, args: dict[str, Any], ctx: Any) -> str:
        if not self.followup_enabled or self.followup_service is None:
            return "回访功能未开启"
        ai = ctx.agent_input
        note = str(args.get("note", "")).strip()
        bucket = str(args.get("delay_bucket", "")).strip() or "tomorrow_afternoon"
        if not note:
            return "note 为空，没排"
        try:
            entry = await self.followup_service.schedule_from_brain(
                note=note,
                delay_bucket=bucket,
                guild_id=getattr(ai, "guild_id", 0),
                channel_id=getattr(ai, "channel_id", 0),
                user_id=getattr(ai, "user_id", 0),
                user_name=getattr(ai, "user_name", None) or "群友",
                source_message_id=getattr(ai, "message_id", 0),
            )
        except Exception as exc:
            logger.warning("[brain_sink] schedule_followup failed: %s", exc)
            return "排回访失败"
        return "已排回访" if entry else "已有同类回访或达上限，没重复排"

    async def remember(self, args: dict[str, Any], ctx: Any) -> str:
        if self.memory_manager is None:
            return "记忆功能未开启"
        ai = ctx.agent_input
        kind = str(args.get("kind", "memory")).strip() or "memory"
        summary = str(args.get("summary", "")).strip()
        if not summary:
            return "没内容可记"
        try:
            from services.memory_manager import MemoryImportance
            await self.memory_manager.record_interaction(
                user_id=getattr(ai, "user_id", 0),
                content=f"[{kind}] {summary}",
                importance=MemoryImportance.MEDIUM.value,
                context={
                    "guild_id": getattr(ai, "guild_id", 0),
                    "channel_id": getattr(ai, "channel_id", 0),
                    "source": "brain_remember",
                    "kind": kind,
                },
            )
        except Exception as exc:
            logger.warning("[brain_sink] remember failed: %s", exc)
            return "记忆写入失败"
        return "记下了"
