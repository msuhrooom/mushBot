"""Phase 2 切流测试：followup 排程入口、live sink、runtime live 分发。"""

import sys
from types import SimpleNamespace

sys.path.insert(0, "src")

from chat.agent.brain_runtime import LiveOutcome, LiveSideEffect
from chat.agent.live_sinks import LiveBrainSink
from chat.agent.runtime import AgentRuntime, AgentInput
from chat.context.context_builder import BotState
from chat.brain.planner import ActionType
from services.followup_service import FollowupService, FollowupRepository


def _followup_service():
    return FollowupService(
        repository=FollowupRepository(mongo_manager=None),  # 内存模式
        local_utc_offset=8,
        llm_client=None,
        max_pending_per_user=5,
        min_gap_minutes=120,
        voice_rendering=False,
    )


# ---------------------------------------------------------------------------
# FollowupService.schedule_from_brain
# ---------------------------------------------------------------------------

async def test_schedule_from_brain_creates_entry():
    svc = _followup_service()
    entry = await svc.schedule_from_brain(
        note="问问 misumi poster 交了吗", delay_bucket="tomorrow",
        guild_id=1, channel_id=2, user_id=3, user_name="misumi",
    )
    assert entry is not None
    assert entry.kind == "brain"
    assert entry.follow_up_text.startswith("问问")
    pending = await svc.list_pending(1)
    assert len(pending) == 1


async def test_schedule_from_brain_dedup():
    svc = _followup_service()
    a = await svc.schedule_from_brain(note="问poster交了吗", delay_bucket="tomorrow",
                                      guild_id=1, channel_id=2, user_id=3, user_name="m")
    b = await svc.schedule_from_brain(note="问poster交了吗", delay_bucket="tomorrow",
                                      guild_id=1, channel_id=2, user_id=3, user_name="m")
    assert a is not None and b is None  # 同 note 同人去重


async def test_schedule_from_brain_unknown_bucket_falls_back():
    svc = _followup_service()
    entry = await svc.schedule_from_brain(note="待会去超市", delay_bucket="瞎写的bucket",
                                          guild_id=1, channel_id=2, user_id=3, user_name="m")
    assert entry is not None  # 认不出的 bucket 回退默认档，不崩


async def test_schedule_from_brain_empty_note():
    svc = _followup_service()
    assert await svc.schedule_from_brain(note="  ", delay_bucket="tomorrow",
                                         guild_id=1, channel_id=2, user_id=3, user_name="m") is None


# ---------------------------------------------------------------------------
# LiveBrainSink
# ---------------------------------------------------------------------------

class _FakeFollowup:
    def __init__(self, entry="E"):
        self.calls = []
        self._entry = entry
    async def schedule_from_brain(self, **kw):
        self.calls.append(kw)
        return self._entry


class _FakeMemory:
    def __init__(self):
        self.calls = []
    async def record_interaction(self, **kw):
        self.calls.append(kw)
        return True


def _ctx(user_id=7):
    ai = SimpleNamespace(guild_id=1, channel_id=2, user_id=user_id, user_name="阿菇")
    return SimpleNamespace(agent_input=ai)


async def test_sink_schedule_followup_routes_and_acks():
    fu = _FakeFollowup()
    sink = LiveBrainSink(followup_service=fu, memory_manager=None)
    msg = await sink.schedule_followup({"note": "买菜", "delay_bucket": "in_2h"}, _ctx())
    assert msg == "已排回访"
    assert fu.calls[0]["note"] == "买菜" and fu.calls[0]["user_name"] == "阿菇"


async def test_sink_schedule_followup_dedup_ack():
    fu = _FakeFollowup(entry=None)  # service 说没排（去重/达上限）
    sink = LiveBrainSink(followup_service=fu, memory_manager=None)
    msg = await sink.schedule_followup({"note": "x", "delay_bucket": "tomorrow"}, _ctx())
    assert "没重复排" in msg


async def test_sink_remember_routes_to_memory():
    mem = _FakeMemory()
    sink = LiveBrainSink(followup_service=None, memory_manager=mem)
    msg = await sink.remember({"kind": "preference", "summary": "misumi爱计算机"}, _ctx())
    assert msg == "记下了"
    assert "misumi爱计算机" in mem.calls[0]["content"]
    assert mem.calls[0]["context"]["kind"] == "preference"


async def test_sink_disabled_paths():
    sink = LiveBrainSink(followup_service=None, memory_manager=None, followup_enabled=False)
    assert "未开启" in await sink.schedule_followup({"note": "x", "delay_bucket": "tomorrow"}, _ctx())
    assert "未开启" in await sink.remember({"kind": "memory", "summary": "y"}, _ctx())


# ---------------------------------------------------------------------------
# AgentRuntime live 分发：brain_mode=live 时走 brain、不碰 planner
# ---------------------------------------------------------------------------

class _FakeAssembler:
    async def build(self, agent_input, recent, bot_state):
        conv = SimpleNamespace(recent_messages=[], memory_snippets=[], knowledge_snippets=[])
        return SimpleNamespace(conversation=conv, memory_snippets=[], knowledge_snippets=[],
                               context_errors={})


class _BoomPlanner:
    async def decide_action(self, **kw):
        raise AssertionError("live 模式不应调用 planner")


class _FakeBrainRuntime:
    def __init__(self, outcome):
        self.outcome = outcome
        self.ran = False
    async def run(self, agent_input, agent_context, *, search_allowed=False):
        self.ran = True
        return self.outcome


def _runtime(brain_outcome, mode="live"):
    return AgentRuntime(
        context_assembler=_FakeAssembler(),
        planner=_BoomPlanner(),
        ai_engine=None, session_manager=None,
        reply_generator=None, reaction_selector=None, mood_manager=None,
        trace_recorder=None,
        brain_runtime=_FakeBrainRuntime(brain_outcome),
        brain_mode=mode,
        ambient_reply_delay_range=(0, 0),
    )


def _input(is_mentioned=False):
    return AgentInput(guild_id=1, channel_id=2, user_id=3, bot_user_id=9,
                      content="哈喽", user_name="阿菇", is_mentioned=is_mentioned)


async def test_runtime_live_dispatches_to_brain_not_planner():
    rt = _runtime(LiveOutcome(kind="reply", reply_text="呜呜呜被夸了", rounds=1))
    out = await rt.handle_message(_input(), recent_messages=[], bot_state=BotState())
    assert out.kind.value == "reply"
    assert out.reply_text == "呜呜呜被夸了"
    assert rt.brain_runtime.ran is True


async def test_runtime_live_silent():
    rt = _runtime(LiveOutcome(kind="no_reply"))
    out = await rt.handle_message(_input(), recent_messages=[], bot_state=BotState())
    assert out.should_send is False
