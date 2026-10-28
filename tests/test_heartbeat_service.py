"""Tests for HeartbeatService (lull/quiet gating + LLM decision)."""

import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from services.heartbeat_service import HeartbeatService


def _svc(llm=None) -> HeartbeatService:
    return HeartbeatService(
        llm_client=llm, local_utc_offset=8,
        lull_minutes=60, active_within_hours=12, self_quiet_hours=2,
    )


# ---------------------------------------------------------------------------
# 安静时段
# ---------------------------------------------------------------------------

def test_is_quiet_now():
    svc = _svc()
    # now_utc 18:00 → 本地 02:00 → 安静
    assert svc.is_quiet_now(datetime(2026, 6, 9, 18, 0, 0)) is True
    # now_utc 06:00 → 本地 14:00 → 不安静
    assert svc.is_quiet_now(datetime(2026, 6, 9, 6, 0, 0)) is False


# ---------------------------------------------------------------------------
# 冷场判定
# ---------------------------------------------------------------------------

NOW = datetime(2026, 6, 9, 12, 0, 0)


def test_lull_needs_human_activity():
    assert _svc().is_lull(now=NOW, last_human_at=None, last_bot_at=None) is False


def test_lull_too_recent_is_not_lull():
    # 30 分钟前还有人说话 → 不算冷场
    assert _svc().is_lull(
        now=NOW, last_human_at=NOW - timedelta(minutes=30), last_bot_at=None
    ) is False


def test_lull_quiet_long_enough():
    # 2 小时没人 + 菇菇也没说过 → 冷场候选
    assert _svc().is_lull(
        now=NOW, last_human_at=NOW - timedelta(hours=2), last_bot_at=None
    ) is True


def test_lull_blocked_if_bot_spoke_recently():
    # 菇菇 30 分钟前刚说过 → 不主动
    assert _svc().is_lull(
        now=NOW,
        last_human_at=NOW - timedelta(hours=2),
        last_bot_at=NOW - timedelta(minutes=30),
    ) is False


def test_lull_ghost_town_skipped():
    # 13 小时没人来 → 鬼城，不硬救
    assert _svc().is_lull(
        now=NOW, last_human_at=NOW - timedelta(hours=13), last_bot_at=None
    ) is False


# ---------------------------------------------------------------------------
# LLM 决策
# ---------------------------------------------------------------------------

class _FakeLLM:
    def __init__(self, response=None, *, available=True, raise_exc=False):
        self._response = response or {}
        self._available = available
        self._raise = raise_exc

    @property
    def is_available(self) -> bool:
        return self._available

    async def json_chat(self, messages, **kwargs):
        if self._raise:
            raise RuntimeError("boom")
        return self._response


async def test_decide_silent_when_llm_says_no():
    d = await _svc(_FakeLLM({"speak": False, "reason": "没啥可说"})).decide(["a: 在吗"])
    assert d.speak is False


async def test_decide_speaks():
    llm = _FakeLLM({"speak": True, "mode": "revive", "message": "大家在忙啥菇～", "reason": "冷场了"})
    d = await _svc(llm).decide(["a: ...", "b: ..."])
    assert d.speak is True
    assert d.mode == "revive"
    assert d.message == "大家在忙啥菇～"


async def test_decide_silent_when_message_empty():
    d = await _svc(_FakeLLM({"speak": True, "message": ""})).decide(["a: hi"])
    assert d.speak is False


async def test_decide_silent_without_llm():
    assert (await _svc(None).decide(["a: hi"])).speak is False


async def test_decide_silent_on_llm_error():
    assert (await _svc(_FakeLLM(raise_exc=True)).decide(["a: hi"])).speak is False


async def test_decide_unknown_mode_falls_back_to_revive():
    llm = _FakeLLM({"speak": True, "mode": "weird", "message": "嗨菇～"})
    d = await _svc(llm).decide(["a: hi"])
    assert d.speak is True and d.mode == "revive"
