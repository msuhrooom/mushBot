"""Best-effort local trace recording for agent runtime decisions.

职责
----
把每次 AgentRuntime.handle_message() 的关键节点快照序列化为 JSON，
追加写入本地 JSONL 文件（每行一个 JSON 对象），供离线分析：

    data/agent_traces.jsonl
    └── {"trace_id": "...", "created_at": "...", "trigger_type": "...", ...}

设计约束
--------
1. **零副作用**：trace 写入失败绝不能影响 Bot 的正常回复流程。
   AgentRuntime 在 finally 块里调用 recorder，recorder 内部用 try/except 兜底。

2. **字段截断**：单个字段超过 MAX_FIELD_LENGTH 时自动截断并加省略号，
   防止一次异常把整个 JSONL 文件撑到几十 MB。

3. **最小依赖**：本模块只依赖标准库，不引用任何业务层代码，
   方便独立测试和移植。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import os
from typing import Any
from uuid import uuid4

logger = logging.getLogger("agent_trace")


# ---------------------------------------------------------------------------
# 截断常量
# ---------------------------------------------------------------------------

# 单个字符串字段的最大长度（超出时截断 + 加 "…"）
MAX_FIELD_LENGTH = 1000

# 列表字段（memory_snippets / knowledge_snippets / sources 等）的最大保留条数
MAX_SNIPPETS = 3


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _truncate(value: Any, max_length: int = MAX_FIELD_LENGTH) -> Any:
    """递归截断字符串、列表和字典中过长的内容。

    处理规则：
    - str  → 超过 max_length 时截断并追加 "…"（省一个字符给省略号）
    - list → 截取前 MAX_SNIPPETS 条，每条递归截断
    - dict → 对每个 value 递归截断，key 不截断
    - 其他 → 原样返回（int / bool / None 等）

    Args:
        value:      待截断的值，可以是任意 JSON 兼容类型。
        max_length: 字符串的最大允许长度，默认 MAX_FIELD_LENGTH。

    Returns:
        截断后的值，类型与输入相同（或 str/list/dict 的新实例）。
    """
    if isinstance(value, str):
        if len(value) <= max_length:
            return value
        return value[: max_length - 1] + "…"   # 截断至 max_length-1 再补省略号

    if isinstance(value, list):
        # 只保留前 MAX_SNIPPETS 条，避免大量片段占满日志
        return [_truncate(item, max_length) for item in value[:MAX_SNIPPETS]]

    if isinstance(value, dict):
        return {key: _truncate(item, max_length) for key, item in value.items()}

    return value  # int / float / bool / None 原样返回


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class AgentTrace:
    """一次 handle_message 调用的完整快照，用于离线 debug 和行为分析。

    字段说明（按时间顺序）
    ----------------------
    trace_id
        UUID hex，唯一标识本次 trace，方便在日志和 JSONL 之间关联。

    created_at
        ISO 8601 UTC 时间戳，格式 "2024-01-01T00:00:00.000000Z"。

    trigger_type
        "ambient"（旁听触发）或 "mention"（@ 触发），
        由 AgentInput.trigger_type 传入。

    input
        消息元数据字典：guild_id / channel_id / user_id / content 等，
        是整个 trace 的"因"。

    context_summary
        处理时的环境快照：guild_name / channel_name / recent_message_count /
        latest_message / bot_state（心情 / 冷却 / 上次发言时间等）。

    memory_snippets
        本次主动召回的记忆片段列表（至多 MAX_SNIPPETS 条被保留）。

    knowledge_snippets
        本次检索到的知识条目列表。

    context_errors
        {"memory": "...", "knowledge": "..."} 格式；记录检索失败的原因。

    decision
        Planner 的决策：action / reasoning / confidence / tool_query。

    search
        SEARCH 决策时的搜索结果：query / ok / summary / sources / failed_reason。
        非 SEARCH 决策时为空字典。

    outcome
        最终结果：kind / should_send / reply_text / reaction / failure_reason。
    """

    # 唯一标识（默认 UUID hex）
    trace_id: str = field(default_factory=lambda: uuid4().hex)
    # 生成时间（UTC ISO 8601）
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    # 触发类型："ambient" 或 "mention"
    trigger_type: str = "ambient"
    # 消息元数据
    input: dict[str, Any] = field(default_factory=dict)
    # 处理时环境快照
    context_summary: dict[str, Any] = field(default_factory=dict)
    # 主动召回的记忆
    memory_snippets: list[str] = field(default_factory=list)
    # 检索到的知识条目
    knowledge_snippets: list[str] = field(default_factory=list)
    # 检索时发生的错误（如有）
    context_errors: dict[str, str] = field(default_factory=dict)
    # Planner 的决策
    decision: dict[str, Any] = field(default_factory=dict)
    # 搜索结果（非 SEARCH 决策时为空）
    search: dict[str, Any] = field(default_factory=dict)
    # 最终 outcome
    outcome: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 化的字典，所有过长字段自动截断。

        截断在序列化时发生，AgentTrace 对象本身保持完整数据，
        只有写入 JSONL 的版本是截断后的。
        """
        return _truncate(
            {
                "trace_id": self.trace_id,
                "created_at": self.created_at,
                "trigger_type": self.trigger_type,
                "input": self.input,
                "context_summary": self.context_summary,
                "memory_snippets": self.memory_snippets,
                "knowledge_snippets": self.knowledge_snippets,
                "context_errors": self.context_errors,
                "decision": self.decision,
                "search": self.search,
                "outcome": self.outcome,
            }
        )


# ---------------------------------------------------------------------------
# 写入器 / 读取器
# ---------------------------------------------------------------------------

class AgentTraceRecorder:
    """将 AgentTrace 以 JSONL 格式追加写入本地文件，不影响运行时行为。

    设计说明
    --------
    - **追加写入**：每次 record() 打开文件追加一行，不持有文件句柄，
      进程重启后自动续写，无需初始化。
    - **目录自动创建**：os.makedirs(exist_ok=True) 确保父目录不存在时自动创建。
    - **双重容错**：外层由 AgentRuntime.handle_message 的 finally 调用，
      recorder 自身内部也有 try/except，双保险确保写入失败不影响主流程。
    - **非线程安全**：asyncio 单线程模型下无竞争，如果未来引入多线程需要加锁。
    """

    def __init__(self, path: str) -> None:
        """
        Args:
            path: JSONL 文件的绝对路径，例如 "/data/agent_traces.jsonl"。
                  父目录不存在时会在首次写入时自动创建。
        """
        self.path = path

    def record(self, trace: AgentTrace) -> None:
        """将一条 AgentTrace 序列化后追加到 JSONL 文件末尾。

        文件格式：每行一个完整 JSON 对象，UTF-8 编码，换行符为 "\\n"。
        ensure_ascii=False 保留中文字符，避免 "\\u4e2d\\u6587" 这样的转义。

        写入失败（磁盘满 / 权限不足 / 路径无效）时静默输出 warning，不抛异常。

        Args:
            trace: 待记录的 AgentTrace 对象。
        """
        try:
            # 确保父目录存在（exist_ok=True 表示目录已存在时不报错）
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                # 序列化 + 换行，to_dict() 内部已完成字段截断
                handle.write(json.dumps(trace.to_dict(), ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("Failed to record agent trace: %s", exc)


class AgentTraceReader:
    """Read local JSONL traces for admin debug commands and replay seeds."""

    def __init__(self, path: str, *, max_scan_lines: int = 5000) -> None:
        self.path = path
        self.max_scan_lines = max(1, max_scan_lines)

    def recent(self, limit: int = 1) -> list[dict[str, Any]]:
        """Return recent traces newest-first.

        Missing files return an empty list. Malformed lines are skipped so a
        partially written line does not break debug commands.
        """
        limit = max(1, min(limit, self.max_scan_lines))
        traces: list[dict[str, Any]] = []
        for line in self._iter_recent_lines():
            trace = self._parse_line(line)
            if not trace:
                continue
            traces.append(trace)
            if len(traces) >= limit:
                break
        return traces

    def find_by_id(self, trace_id: str) -> dict[str, Any] | None:
        """Find a trace by full id or unique prefix, scanning newest-first."""
        trace_id = trace_id.strip()
        if not trace_id:
            return None
        for line in self._iter_recent_lines():
            trace = self._parse_line(line)
            if not trace:
                continue
            current_id = str(trace.get("trace_id", ""))
            if current_id == trace_id or current_id.startswith(trace_id):
                return trace
        return None

    @staticmethod
    def build_replay_seed(trace: dict[str, Any]) -> dict[str, Any]:
        """Build a minimal replay seed from a trace without executing runtime."""
        context_summary = trace.get("context_summary") or {}
        return {
            "trace_id": trace.get("trace_id", ""),
            "created_at": trace.get("created_at", ""),
            "trigger_type": trace.get("trigger_type", "ambient"),
            "input": trace.get("input") or {},
            "bot_state": context_summary.get("bot_state") or {},
            "recent": {
                "message_count": context_summary.get("recent_message_count", 0),
                "latest_message": context_summary.get("latest_message", ""),
                "guild_name": context_summary.get("guild_name", ""),
                "channel_name": context_summary.get("channel_name", ""),
            },
            "expected_decision": trace.get("decision") or {},
            "expected_outcome": trace.get("outcome") or {},
        }

    def _iter_recent_lines(self):
        if not os.path.exists(self.path):
            return

        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                lines = handle.readlines()[-self.max_scan_lines :]
        except Exception as exc:
            logger.warning("Failed to read agent traces: %s", exc)
            return

        for line in reversed(lines):
            if line.strip():
                yield line

    @staticmethod
    def _parse_line(line: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            logger.warning("Skipping malformed agent trace line: %s", exc)
            return None
        if not isinstance(parsed, dict):
            logger.warning("Skipping non-object agent trace line")
            return None
        return parsed
