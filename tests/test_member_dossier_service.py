"""Tests for MemberDossierService — incremental synthesis + storage."""

import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from services.member_dossier_service import (
    MemberDossier,
    MemberDossierRepository,
    MemberDossierService,
)


class _FakeLLM:
    """假 LLM：每次 json_chat 返回预设响应，记录调用次数与最后 prompt。"""

    def __init__(self, response=None, *, available=True, raise_exc=False):
        self._response = response or {
            "impression": "表面摆烂实则很拼，老说不打了第二天又在打。",
            "facts": ["舞萌肝帝", "考试钉子户"],
            "one_liner": "嘴上摆烂手上很诚实",
            "relationship": "friend",
        }
        self._available = available
        self._raise = raise_exc
        self.calls = 0
        self.last_user_prompt = ""

    @property
    def is_available(self) -> bool:
        return self._available

    async def json_chat(self, messages, **kwargs):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        self.last_user_prompt = messages[-1]["content"]
        return self._response


def _svc(llm=None) -> MemberDossierService:
    return MemberDossierService(MemberDossierRepository(None), llm_client=llm)


NOW = datetime(2026, 6, 12, 6, 0, 0)
_COMMON = dict(guild_id=1, user_id=100, display_name="SANPUKO")


# ---------------------------------------------------------------------------
# 基本合成
# ---------------------------------------------------------------------------

async def test_generate_creates_dossier():
    llm = _FakeLLM()
    svc = _svc(llm)

    d = await svc.generate_or_update(
        recent_lines=["待会要去打舞萌", "这次一定上15000", "啊又寄了"],
        now=NOW, **_COMMON,
    )
    assert d is not None
    assert d.impression
    assert d.facts == ["舞萌肝帝", "考试钉子户"]
    assert d.one_liner == "嘴上摆烂手上很诚实"
    assert d.relationship == "friend"
    assert d.observed_messages == 3
    assert 0 < d.confidence < 1

    # 入库可取回
    got = await svc.get(1, 100)
    assert got is not None and got.one_liner == "嘴上摆烂手上很诚实"


async def test_update_accumulates_observed_count():
    llm = _FakeLLM()
    svc = _svc(llm)

    await svc.generate_or_update(recent_lines=["a", "b"], now=NOW, **_COMMON)
    d2 = await svc.generate_or_update(recent_lines=["c", "d", "e"], now=NOW, **_COMMON)

    assert d2.observed_messages == 5          # 2 + 3 累加
    # 第二次合成时，已有印象应被带进 prompt 供 LLM 参考
    assert "已有印象" in llm.last_user_prompt


async def test_first_seen_preserved_across_updates():
    svc = _svc(_FakeLLM())
    first = datetime(2026, 6, 1, 0, 0, 0)
    later = datetime(2026, 6, 12, 0, 0, 0)

    d1 = await svc.generate_or_update(recent_lines=["x"], now=first, **_COMMON)
    d2 = await svc.generate_or_update(recent_lines=["y"], now=later, **_COMMON)

    assert d2.first_seen == d1.first_seen == first
    assert d2.last_active == later


async def test_aliases_track_renames():
    svc = _svc(_FakeLLM())
    await svc.generate_or_update(
        guild_id=1, user_id=100, display_name="老名字",
        recent_lines=["hi"], now=NOW,
    )
    d = await svc.generate_or_update(
        guild_id=1, user_id=100, display_name="新名字",
        recent_lines=["yo"], now=NOW,
    )
    assert d.display_name == "新名字"
    assert "老名字" in d.aliases


# ---------------------------------------------------------------------------
# 护栏 / 降级
# ---------------------------------------------------------------------------

async def test_discovered_aliases_merged():
    llm = _FakeLLM({
        "impression": "x", "facts": [], "one_liner": "y",
        "relationship": "friend", "aliases": ["草神", "三铺"],
    })
    svc = _svc(llm)
    d = await svc.generate_or_update(
        recent_lines=["a"], reference_lines=["Bob：草神又寄了"], now=NOW, **_COMMON
    )
    assert "草神" in d.aliases and "三铺" in d.aliases
    # 别人提到ta的话应被喂进 prompt
    assert "别人提到ta" in llm.last_user_prompt


async def test_aliases_accumulate_and_keep_existing():
    svc = _svc(_FakeLLM({
        "impression": "x", "facts": [], "one_liner": "y",
        "relationship": "friend", "aliases": ["草神"],
    }))
    await svc.generate_or_update(recent_lines=["a"], now=NOW, **_COMMON)
    # 第二轮只发现"三铺"，但已有的"草神"应保留
    svc.llm_client = _FakeLLM({
        "impression": "x2", "facts": [], "one_liner": "y2",
        "relationship": "friend", "aliases": ["三铺"],
    })
    d = await svc.generate_or_update(recent_lines=["b"], now=NOW, **_COMMON)
    assert "草神" in d.aliases and "三铺" in d.aliases


async def test_display_name_never_an_alias():
    svc = _svc(_FakeLLM({
        "impression": "x", "facts": [], "one_liner": "y",
        "relationship": "friend", "aliases": ["SANPUKO", "草神"],   # 含本名
    }))
    d = await svc.generate_or_update(recent_lines=["a"], now=NOW, **_COMMON)
    assert "SANPUKO" not in d.aliases     # 本名不进别名
    assert "草神" in d.aliases


async def test_no_llm_returns_none():
    svc = _svc(None)
    d = await svc.generate_or_update(recent_lines=["a", "b"], now=NOW, **_COMMON)
    assert d is None


async def test_empty_lines_returns_none():
    svc = _svc(_FakeLLM())
    d = await svc.generate_or_update(recent_lines=["  ", ""], now=NOW, **_COMMON)
    assert d is None


async def test_llm_error_returns_none_and_keeps_old():
    # 先有一份好的
    svc = _svc(_FakeLLM())
    good = await svc.generate_or_update(recent_lines=["a"], now=NOW, **_COMMON)
    assert good is not None

    # 再来一次但 LLM 崩了 → 返回 None，旧档案不动
    svc.llm_client = _FakeLLM(raise_exc=True)
    d = await svc.generate_or_update(recent_lines=["b"], now=NOW, **_COMMON)
    assert d is None
    still = await svc.get(1, 100)
    assert still.observed_messages == good.observed_messages


async def test_invalid_relationship_falls_back():
    llm = _FakeLLM({
        "impression": "嗯。", "facts": [], "one_liner": "谜之群友",
        "relationship": "bestie",       # 不合法
    })
    svc = _svc(llm)
    d = await svc.generate_or_update(recent_lines=["a"], now=NOW, **_COMMON)
    assert d.relationship == "stranger"   # 无已有档案 → 回退默认


# ---------------------------------------------------------------------------
# 取 one-liner（Phase 2 注入用）
# ---------------------------------------------------------------------------

async def test_get_one_liner_when_confident():
    svc = _svc(_FakeLLM())
    assert await svc.get_one_liner(1, 100) is None    # 还没有
    # 喂够发言，confidence 越过门槛，brain 才看得到
    await svc.generate_or_update(recent_lines=[f"m{i}" for i in range(12)], now=NOW, **_COMMON)
    assert await svc.get_one_liner(1, 100) == "嘴上摆烂手上很诚实"


async def test_one_liner_gated_by_confidence():
    svc = _svc(_FakeLLM())
    # 只有几条发言 → confidence 太低 → 不喂给 brain（返回 None）
    d = await svc.generate_or_update(recent_lines=["a", "b", "c"], now=NOW, **_COMMON)
    assert d is not None and d.one_liner               # 档案本身有 one_liner
    assert await svc.get_one_liner(1, 100) is None      # 但 brain 注入被门挡住


async def test_one_liner_cache_refreshed_on_update():
    svc = _svc(_FakeLLM())
    lines = [f"m{i}" for i in range(12)]
    await svc.generate_or_update(recent_lines=lines, now=NOW, **_COMMON)
    assert await svc.get_one_liner(1, 100) == "嘴上摆烂手上很诚实"   # 进缓存

    # 换个 one_liner 再更新一次 → 缓存应被刷新成新值
    svc.llm_client = _FakeLLM({
        "impression": "变了。", "facts": [], "one_liner": "新的印象",
        "relationship": "close",
    })
    await svc.generate_or_update(recent_lines=lines, now=NOW, **_COMMON)
    assert await svc.get_one_liner(1, 100) == "新的印象"


# ---------------------------------------------------------------------------
# 仓库
# ---------------------------------------------------------------------------

def test_format_for_display_shows_all_chronicles():
    # 展示时传入的全部相关大事记都要渲染出来（不再截断到 3 条）
    d = MemberDossier(guild_id=1, user_id=1, display_name="X", impression="hi")
    out = d.format_for_display(chronicles=[f"[2026-06-{i:02d}] e{i}" for i in range(1, 13)])
    assert out.count("•") == 12
    assert "相关大事记（12）" in out


async def test_repo_delete_and_list():
    repo = MemberDossierRepository(None)
    await repo.upsert(MemberDossier(guild_id=1, user_id=1, display_name="A",
                                    impression="x", last_active=datetime(2026, 6, 1)))
    await repo.upsert(MemberDossier(guild_id=1, user_id=2, display_name="B",
                                    impression="y", last_active=datetime(2026, 6, 2)))
    await repo.upsert(MemberDossier(guild_id=2, user_id=3, display_name="C",
                                    impression="z"))

    listed = await repo.list_for_guild(1)
    assert [d.display_name for d in listed] == ["B", "A"]   # last_active 降序
    assert await repo.delete(1, 1) is True
    assert await repo.delete(1, 1) is False
    assert len(await repo.list_for_guild(1)) == 1
