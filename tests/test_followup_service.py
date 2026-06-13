"""Tests for FollowupService detection + scheduling (Phase 1, rule-based)."""

import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from services.followup_service import (
    FollowupEntry,
    FollowupRepository,
    FollowupService,
)


def _svc() -> FollowupService:
    # 内存模式 + 固定 UTC+8，便于断言"明天下午"等本地语义
    return FollowupService(FollowupRepository(None), local_utc_offset=8)


# now_utc 06:00 → 本地 14:00（白天，便于算相对延迟不被安静时段钳制）
DAYTIME = datetime(2026, 6, 9, 6, 0, 0)


# ---------------------------------------------------------------------------
# 命中：基本两类
# ---------------------------------------------------------------------------

def test_errand_soon():
    intent = _svc().detect_intent("待会我要去超市", DAYTIME)
    assert intent is not None
    assert intent.kind == "errand"
    assert "超市" in intent.follow_up_text
    # 待会 → 相对 ~150 分钟
    assert 140 * 60 <= intent.delay_seconds <= 160 * 60
    assert intent.dedup_token.startswith("errand:")


def test_exam_tomorrow_afternoon():
    intent = _svc().detect_intent("明天我要考试，好紧张", DAYTIME)
    assert intent is not None
    assert intent.kind == "exam"
    assert "考" in intent.follow_up_text
    # 本地 14:00 → 明天 14:00，再加 1-10 分钟随机偏移
    assert 86400 + 60 <= intent.delay_seconds <= 86400 + 10 * 60


def test_interview_uses_interview_template():
    intent = _svc().detect_intent("我明天有个面试", DAYTIME)
    assert intent is not None and intent.kind == "exam"
    assert "面试" in intent.follow_up_text


# ---------------------------------------------------------------------------
# 精度护栏：不该命中的情况
# ---------------------------------------------------------------------------

def test_directed_at_other_person_skipped():
    # 对别人说的（有"你"、无"我"）不该排给说话人
    assert _svc().detect_intent("你明天考试加油鸭", DAYTIME) is None


def test_self_even_with_at_other_is_kept():
    # 同时 @ 别人但出现"我" → 仍按说话人自己处理
    intent = _svc().detect_intent("@张三 我明天要考试", DAYTIME)
    assert intent is not None and intent.kind == "exam"


def test_no_future_cue_skipped():
    assert _svc().detect_intent("超市的菜好贵啊", DAYTIME) is None


def test_no_category_skipped():
    assert _svc().detect_intent("明天天气应该不错", DAYTIME) is None


def test_completed_report_skipped():
    # 事后汇报不排程（含"考完"）
    assert _svc().detect_intent("我考完试啦，明天去超市", DAYTIME) is None


# ---------------------------------------------------------------------------
# 安静时段钳制
# ---------------------------------------------------------------------------

def test_soon_keeps_relative_delay_even_at_night():
    svc = _svc()
    # now_utc 15:30 -> 本地 23:30；"待会"必须是过一会，不能推成明早 8 点。
    now = datetime(2026, 6, 9, 15, 30, 0)
    intent = svc.detect_intent("待会去趟超市", now)
    assert intent is not None
    due_local = (now + timedelta(seconds=intent.delay_seconds)) + timedelta(hours=8)
    assert 151 * 60 <= intent.delay_seconds <= 160 * 60
    assert due_local.hour == 2


def test_absolute_quiet_hours_still_push_to_morning():
    svc = _svc()
    # now_utc 13:00 -> 本地 21:00；默认今天 19:00 已过，改为 soon_minutes 后
    # 落到深夜，所以非"待会"的绝对/默认排程仍避开安静时段。
    now = datetime(2026, 6, 9, 13, 0, 0)
    intent = svc.detect_intent("今晚我要去超市", now)
    assert intent is not None
    due_local = (now + timedelta(seconds=intent.delay_seconds)) + timedelta(hours=8)
    assert due_local.hour == 8


def test_explicit_clock_time_is_used():
    svc = _svc()
    intent = svc.detect_intent("明天9点我要考试", DAYTIME)
    assert intent is not None
    due_local = (DAYTIME + timedelta(seconds=intent.delay_seconds)) + timedelta(hours=8)
    assert due_local.day == 10
    assert due_local.hour == 12
    assert 1 <= due_local.minute <= 10


# ---------------------------------------------------------------------------
# detect_and_schedule + 去重
# ---------------------------------------------------------------------------

async def test_detect_and_schedule_persists_and_dedups():
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)

    first = await svc.detect_and_schedule(text="明天我要考试", **common)
    assert first.entry is not None
    assert first.entry.dedup_key == "100:" + first_token(first.entry)

    # 同人同类同天再说一次 → 去重，entry 为 None
    second = await svc.detect_and_schedule(text="对了明天还有考试", **common)
    assert second.entry is None

    pending = await svc.list_pending(1)
    assert len(pending) == 1


async def test_same_message_scheduled_once_across_paths():
    """同一条原消息被两路（detect + brain）看到，只排一条；不同消息各排一条。"""
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三")

    # 轻量检测先为消息 #555 排了"买菜"
    first = await svc.detect_and_schedule(
        text="待会我要去买菜", source_message_id=555, now=DAYTIME, **common
    )
    assert first.entry is not None

    # brain 对同一条消息 #555 也想排 → 被原消息护栏挡住
    dup = await svc.schedule_from_brain(
        note="买到啥好吃的了菇～", delay_bucket="in_2h",
        source_message_id=555, now=DAYTIME, **common,
    )
    assert dup is None

    # 另一条消息 #666（不同事）仍能照常排
    other = await svc.schedule_from_brain(
        note="今天面试顺利吗菇～", delay_bucket="tomorrow_afternoon",
        source_message_id=666, now=DAYTIME, **common,
    )
    assert other is not None
    assert len(await svc.list_pending(1)) == 2


async def test_message_guard_skipped_when_no_message_id():
    """未带原消息 id（=0）时护栏不生效，沿用旧行为可排多条。"""
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)

    a = await svc.detect_and_schedule(text="待会我要去买菜", **common)
    b = await svc.schedule_from_brain(
        note="今天考得咋样菇～", delay_bucket="tomorrow_afternoon", **common
    )
    assert a.entry is not None and b is not None


async def test_clear_all_wipes_everything_and_resets_cap():
    svc = _svc()
    c1 = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三")
    fired = (await svc.detect_and_schedule(text="待会我要去超市", now=DAYTIME, **c1)).entry
    await svc.repository.claim(fired.entry_id)                       # 制造一条 fired
    await svc.detect_and_schedule(text="明天我要考试", now=DAYTIME, **c1)
    await svc.detect_and_schedule(text="明天我要考试", guild_id=2, channel_id=10,
                                  user_id=200, user_name="李四", now=DAYTIME)

    n = await svc.clear_all(1)
    assert n == 2                                  # fired(超市) + pending(考试) 都清
    assert await svc.list_pending(1) == []         # 待发清空 = pending 上限也复位
    assert len(await svc.list_pending(2)) == 1     # 别的 guild 不受影响


async def test_detect_and_schedule_returns_none_when_no_intent():
    svc = _svc()
    out = await svc.detect_and_schedule(
        text="今天天气真好", guild_id=1, channel_id=10,
        user_id=100, user_name="张三", now=DAYTIME,
    )
    assert out.entry is None
    assert await svc.list_pending(1) == []


def first_token(entry) -> str:
    # entry.dedup_key 形如 "100:exam:2026-06-10"，取后面的 token 部分
    return entry.dedup_key.split(":", 1)[1]


# ---------------------------------------------------------------------------
# Phase 2：LLM 检测路径（用假 client 注入，不打真 API）
# ---------------------------------------------------------------------------

class _FakeLLM:
    def __init__(self, response=None, *, available=True, raise_exc=False,
                 chat_response="渲染后的菇菇腔～"):
        self._response = response or {}
        self._available = available
        self._raise = raise_exc
        self._chat_response = chat_response
        self.calls = 0

    @property
    def is_available(self) -> bool:
        return self._available

    async def json_chat(self, messages, **kwargs):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        return self._response

    async def chat(self, messages, **kwargs):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        return self._chat_response


def _llm_svc(llm) -> FollowupService:
    return FollowupService(FollowupRepository(None), local_utc_offset=8, llm_client=llm)


_COMMON = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)


async def test_llm_schedules_with_ack_and_bucket():
    llm = _FakeLLM({
        "has_followup": True,
        "kind": "exam",
        "delay_bucket": "tomorrow_afternoon",
        "immediate_ack": "考试加油菇！",
        "follow_up_text": "今天考得咋样菇～",
    })
    res = await _llm_svc(llm).detect_and_schedule(text="我明天要考试", **_COMMON)
    assert llm.calls == 1
    assert res.entry is not None
    assert res.entry.kind == "exam"
    assert res.entry.follow_up_text == "今天考得咋样菇～"
    assert res.immediate_ack == "考试加油菇！"
    # tomorrow_afternoon：本地 14:00 → 次日 14:00，再加 1-10 分钟随机偏移
    assert 86400 + 60 <= (res.entry.due_at - DAYTIME).total_seconds() <= 86400 + 10 * 60


async def test_llm_relative_bucket():
    llm = _FakeLLM({
        "has_followup": True, "kind": "errand", "delay_bucket": "in_2h",
        "immediate_ack": "", "follow_up_text": "买到啥了菇～",
    })
    res = await _llm_svc(llm).detect_and_schedule(text="我待会去趟超市", **_COMMON)
    assert res.entry is not None
    assert res.immediate_ack is None           # 空字符串 → None
    assert 2 * 3600 + 60 <= (res.entry.due_at - DAYTIME).total_seconds() <= 2 * 3600 + 10 * 60


async def test_llm_relative_bucket_keeps_relative_delay_at_night():
    llm = _FakeLLM({
        "has_followup": True, "kind": "errand", "delay_bucket": "in_2h",
        "immediate_ack": "", "follow_up_text": "买到啥了菇～",
    })
    now = datetime(2026, 6, 9, 15, 30, 0)  # 本地 23:30
    res = await _llm_svc(llm).detect_and_schedule(
        text="我待会去趟超市",
        guild_id=1,
        channel_id=10,
        user_id=100,
        user_name="张三",
        now=now,
    )
    assert res.entry is not None
    assert 2 * 3600 + 60 <= (res.entry.due_at - now).total_seconds() <= 2 * 3600 + 10 * 60
    due_local = res.entry.due_at + timedelta(hours=8)
    assert due_local.hour == 1


async def test_llm_says_no_returns_empty():
    llm = _FakeLLM({"has_followup": False})
    res = await _llm_svc(llm).detect_and_schedule(text="我待会去吃饭", **_COMMON)
    assert llm.calls == 1                       # 过了预筛，调了 LLM
    assert res.entry is None


async def test_prefilter_skips_llm_when_no_future_cue():
    llm = _FakeLLM({"has_followup": True, "kind": "exam",
                    "delay_bucket": "in_2h", "follow_up_text": "x"})
    res = await _llm_svc(llm).detect_and_schedule(text="今天天气真好", **_COMMON)
    assert llm.calls == 0                       # 预筛挡掉，根本没调 LLM
    assert res.entry is None


async def test_llm_failure_falls_back_to_rules():
    llm = _FakeLLM(raise_exc=True)
    res = await _llm_svc(llm).detect_and_schedule(text="我明天要考试", **_COMMON)
    assert llm.calls == 1                       # 调了但抛错
    assert res.entry is not None                # 降级到规则仍排上
    assert res.entry.kind == "exam"
    assert res.immediate_ack is None            # 规则路径不产出 ack


# ---------------------------------------------------------------------------
# Phase 3：触发时语气渲染 + 每日上限
# ---------------------------------------------------------------------------

def _entry(**over) -> FollowupEntry:
    base = dict(
        entry_id="e1", guild_id=1, channel_id=10, user_id=100, user_name="张三",
        follow_up_text="基础文案", due_at=DAYTIME, trigger_text="待会去超市",
    )
    base.update(over)
    return FollowupEntry(**base)


async def test_render_text_uses_llm():
    llm = _FakeLLM(chat_response="超市回来啦菇？给菇菇带啥了呀～")
    out = await _llm_svc(llm).render_text(_entry(), mood="happy")
    assert out == "超市回来啦菇？给菇菇带啥了呀～"


async def test_render_text_falls_back_without_llm():
    out = await _svc().render_text(_entry())     # 无 LLM
    assert out == "基础文案"


async def test_render_text_respects_disabled_flag():
    llm = _FakeLLM(chat_response="不该用到的渲染")
    svc = FollowupService(FollowupRepository(None), local_utc_offset=8,
                          llm_client=llm, voice_rendering=False)
    out = await svc.render_text(_entry())
    assert out == "基础文案"                       # 关了开关 → 用存好的文案


async def test_render_text_falls_back_on_llm_error():
    llm = _FakeLLM(raise_exc=True)
    out = await _llm_svc(llm).render_text(_entry())
    assert out == "基础文案"                       # 渲染失败不影响派发


async def test_pending_cap_limits_outstanding():
    svc = FollowupService(FollowupRepository(None), local_utc_offset=8,
                          max_pending_per_user=2)
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)
    r1 = await svc.detect_and_schedule(text="明天我要考试", **common)
    r2 = await svc.detect_and_schedule(text="待会我要去超市", **common)
    r3 = await svc.detect_and_schedule(text="我准备明天去医院看牙", **common)
    assert r1.entry is not None and r2.entry is not None
    assert r3.entry is None                       # 待发已达上限 2，第 3 条不排
    assert len(await svc.list_pending(1)) == 2


async def test_min_gap_spaces_out_same_user():
    svc = FollowupService(FollowupRepository(None), local_utc_offset=8,
                          max_pending_per_user=10, min_gap_minutes=120)
    c = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)
    e1 = (await svc.detect_and_schedule(text="待会我要去买菜", **c)).entry
    e2 = (await svc.detect_and_schedule(text="待会我要去超市", **c)).entry   # 同人、时间相近
    assert e1 is not None and e2 is not None
    # 两条 due_at 被错开到至少间隔 2 小时
    assert abs((e2.due_at - e1.due_at).total_seconds()) >= 120 * 60 - 1


# ---------------------------------------------------------------------------
# Phase 4：回报感知 → 撤掉待发回访
# ---------------------------------------------------------------------------

async def test_report_back_cancels_matching():
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)
    await svc.detect_and_schedule(text="待会我要去超市", **common)
    assert len(await svc.list_pending(1)) == 1

    cancelled = await svc.note_report_back(
        text="超市回来了，买了牛奶", guild_id=1, user_id=100
    )
    assert len(cancelled) == 1
    assert await svc.list_pending(1) == []


async def test_report_back_exam_done_verb():
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)
    await svc.detect_and_schedule(text="明天我要考试", **common)
    cancelled = await svc.note_report_back(text="考完了好累", guild_id=1, user_id=100)
    assert len(cancelled) == 1


async def test_report_back_no_false_cancel():
    svc = _svc()
    common = dict(guild_id=1, channel_id=10, user_id=100, user_name="张三", now=DAYTIME)
    await svc.detect_and_schedule(text="待会我要去超市", **common)
    # "电影看完了" 与"超市"无话题关联 → 不该撤
    cancelled = await svc.note_report_back(text="电影看完了", guild_id=1, user_id=100)
    assert cancelled == []
    assert len(await svc.list_pending(1)) == 1
