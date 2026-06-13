"""Tests for member_dossier cog helpers (pagination)."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from cogs.member_dossier import _paginate_text, _build_buckets, PAGE_CHAR_LIMIT


def test_paginate_single_page():
    assert _paginate_text("a\nb\nc") == ["a\nb\nc"]


def test_paginate_splits_long_text_under_limit():
    text = "\n".join("x" * 100 for _ in range(60))   # ~6000 chars
    pages = _paginate_text(text)
    assert len(pages) >= 3
    assert all(len(p) <= PAGE_CHAR_LIMIT for p in pages)


def test_paginate_keeps_lines_intact():
    # 行不被从中间切断：每页拆回的行都是原始行之一
    lines = [f"line-{i}" for i in range(500)]
    pages = _paginate_text("\n".join(lines))
    rejoined = "\n".join(pages).split("\n")
    assert rejoined == lines


def test_paginate_hard_splits_overlong_single_line():
    pages = _paginate_text("y" * 5000)
    assert len(pages) == 1
    assert len(pages[0]) <= PAGE_CHAR_LIMIT


# ---------------------------------------------------------------------------
# _build_buckets：本人发言 + 别人提到ta（别名发现素材）
# ---------------------------------------------------------------------------

def test_build_buckets_collects_own_lines_and_references():
    msgs = [
        (1, "Alice", "今天好累", set()),
        (2, "Bob", "Alice你又在摸鱼", set()),     # 文本点名 Alice
        (3, "Carol", "草神今天上分了", {1}),       # @Alice + 用外号"草神"
    ]
    b = _build_buckets(msgs)
    assert b[1]["name"] == "Alice"
    assert b[1]["lines"] == ["今天好累"]
    mentions = b[1]["mentions"]
    assert any(m.startswith("Bob：") for m in mentions)
    assert any(m.startswith("Carol：") for m in mentions)


def test_build_buckets_no_self_reference():
    # 自己说到自己的名字不算"别人提到"
    msgs = [(1, "Alice", "Alice我自己碎碎念", set())]
    b = _build_buckets(msgs)
    assert b[1]["lines"] == ["Alice我自己碎碎念"]
    assert b[1]["mentions"] == []


def test_build_buckets_only_user_id_scans_all_but_buckets_one():
    msgs = [
        (1, "Alice", "hi", set()),
        (2, "Bob", "Alice快出来", set()),    # 别人提到 Alice
        (2, "Bob", "无关的话", set()),
    ]
    b = _build_buckets(msgs, only_user_id=1)
    assert set(b.keys()) == {1}              # 只给目标建桶
    assert b[1]["lines"] == ["hi"]
    assert any("Bob" in m for m in b[1]["mentions"])  # 仍收集了别人对ta的称呼
