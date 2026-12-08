"""Live tool-calling brain loop (Phase 2).

与 brain.py 里的影子 ``AgentBrain`` 不同，本模块**真正执行**：多轮 function-calling、
执行 search 把结果喂回再续答、执行 schedule_followup / remember 这些副作用，最终
产出一个 ``LiveOutcome`` 交给 cog。

发送闸门不变量
--------------
cog 仍是唯一触达 Discord 的地方：reply / react 经 ``_claim_reply`` 发出。本循环只
决定"要发什么"和执行**不触达 Discord** 的副作用（写库 / 排回访），绝不直接 send。

为什么不直接复用 runtime.AgentOutcome
-------------------------------------
runtime.py 已经 ``import brain``；若 brain_runtime 再 ``import runtime`` 会形成
循环导入。这里用解耦的 ``LiveOutcome``，cog 在切流时做一次浅映射即可。

循环协议
--------
每轮调用 ``chat_with_tools`` 拿到若干 tool_calls，按 OpenAI 协议把 assistant
（带 tool_calls）连同每个 call 的 ``role: tool`` 结果一并追加，再决定：
  - 出现 reply / react / stay_silent（终止工具）→ 收尾返回。
  - 出现 search（续答工具）→ 执行搜索、喂回结果、进入下一轮。
  - 只有副作用工具 → 已执行，菇菇保持安静（no_reply）。
轮数上限 ``max_rounds`` 兜底，避免 search↔reply 打转。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from services.llm_client import LLMClient
from .brain import LIVE_BRAIN_SYSTEM_PROMPT, build_shadow_tool_registry
from .tools import ToolRegistry

logger = logging.getLogger("brain_runtime")

# 工具分类：终止 / 续答 / 副作用
_TERMINAL = frozenset({"reply", "react", "stay_silent"})
_CONTINUE = frozenset({"search"})
_SIDE_EFFECT = frozenset({"schedule_followup", "remember"})

# 连续被 cue/回复超过这个次数，就在 prompt 里软提示模型该收着点（见 _build_messages）。
# 硬性的机械地板冷却阈值在 ai_chat.py 里（MENTION_STREAK_HARD_CAP），两层配合。
MENTION_STREAK_HINT_THRESHOLD = 3

# 人设禁止 reply 文字里出现 emoji；这里覆盖常见 emoji / 符号区段后整体剥离。
_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"  # 杂项符号与象形文字、补充符号
    "\U00002600-\U000027bf"  # 杂项符号 + dingbats
    "\U0001f1e6-\U0001f1ff"  # 区域指示符（国旗）
    "\U0000fe00-\U0000fe0f"  # variation selectors
    "\U00002b00-\U00002bff"  # 杂项符号与箭头
    "\U00002190-\U000021ff"  # 箭头
    "]+",
    flags=re.UNICODE,
)


def strip_emoji(text: str) -> str:
    """去掉文字里的 emoji，保留普通中英文标点。"""
    return _EMOJI_RE.sub("", text).strip()


# 二段式/卖萌词的轻量自检：不用正则套模式——像"恋恋这是被带着环游深圳了呀"这种没有
# 标点分隔、复述和反应融成一个分句的违规，规则很难稳定命中，改用一次极小的专用 LLM
# 调用做语义判断。只问结构和用词两件事，命中就只输出改写后保留反应半句的新版本。
_TONE_CHECK_SYSTEM_PROMPT = (
    "你在给另一个模型的草稿回复做轻量复查，只做结构和用词两件事，不做别的修改。\n"
    "判断草稿是不是「复述触发消息的内容 + 再接一句反应/评价」拼出来的——不管有没有标点"
    "分隔，不管收尾是夸张感叹还是「呀/呢/啊/是吧/了吧」这类日常语气词，只要是这个结构就算命中。\n"
    "同时检查草稿里有没有「喵」「呜呜呜」「QAQ」「QwQ」这几个词。\n"
    "命中任意一条：只输出改写后的新版本——删掉复述部分、只留反应那半句，并去掉这几个禁用词，"
    "不要解释、不要加引号。\n"
    "两条都没命中：原样输出草稿本身，一个字都不要改，不要加引号、不要解释。"
)


def _build_tone_check_messages(trigger_content: str, draft: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _TONE_CHECK_SYSTEM_PROMPT},
        {"role": "user", "content": f"触发消息: {trigger_content}\n草稿回复: {draft}"},
    ]


@dataclass(frozen=True)
class LiveSideEffect:
    """循环里已执行的一次副作用（schedule_followup / remember）。"""

    type: str
    args: dict[str, Any] = field(default_factory=dict)
    ok: bool = True
    detail: str = ""


@dataclass
class LiveOutcome:
    """一次 live 运行的最终结果，交给 cog 执行发送（经 _claim_reply）。"""

    kind: str = "no_reply"  # reply | react | no_reply
    reply_text: str = ""
    reaction: str = ""
    side_effects: list[LiveSideEffect] = field(default_factory=list)
    rounds: int = 0
    latency_ms: int = 0
    status: str = "ok"  # ok | error
    error: str = ""

    @property
    def should_send(self) -> bool:
        if self.kind == "reply":
            return bool(self.reply_text)
        if self.kind == "react":
            return bool(self.reaction)
        return False


@dataclass(frozen=True)
class BrainContext:
    """传给副作用 sink 的运行上下文。"""

    agent_input: Any
    agent_context: Any
    search_allowed: bool = False


class BrainSink(Protocol):
    """副作用执行器：app_services 注入真实实现，测试注入假实现。

    返回一句简短文本作为喂回模型的 tool 结果（例如 "已排明天的回访"）。
    """

    async def schedule_followup(self, args: dict[str, Any], ctx: BrainContext) -> str:
        ...

    async def remember(self, args: dict[str, Any], ctx: BrainContext) -> str:
        ...


class BrainRuntime:
    """驱动 live tool-calling 循环。无状态，可在多 guild 间复用。"""

    def __init__(
        self,
        llm_client: LLMClient,
        *,
        registry: ToolRegistry | None = None,
        model: str | None = None,
        sink: Optional[BrainSink] = None,
        search_tool: Any = None,
        post_process=None,
        max_rounds: int = 3,
        temperature: float = 0.3,
        max_tokens: int = 300,
        timeout: float = 20.0,
    ) -> None:
        self.llm_client = llm_client
        # 复用影子注册表的 schema（工具定义一致）；handler 不在循环里被调用。
        self.registry = registry or build_shadow_tool_registry()
        self.model = model
        self.sink = sink
        self.search_tool = search_tool
        # 与 cog 的 _post_process_reply 一致：截断 / 口癖等。默认恒等。
        self.post_process = post_process or (lambda text: text)
        self.max_rounds = max_rounds
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    async def run(
        self,
        agent_input: Any,
        agent_context: Any,
        *,
        search_allowed: bool = False,
    ) -> LiveOutcome:
        """跑完整 live 循环，返回 LiveOutcome（永不抛异常）。"""
        started = time.monotonic()
        outcome = LiveOutcome()
        try:
            outcome = await self._run_rounds(agent_input, agent_context, search_allowed, outcome)
            # 二段式/卖萌词轻量自检：只在真的要发文字时跑一次，react/stay_silent/no_reply
            # 完全不受影响，不增加那些路径的开销（见 _check_and_fix_tone）。
            if outcome.kind == "reply" and outcome.reply_text:
                fixed = await self._check_and_fix_tone(outcome.reply_text, agent_input)
                if fixed:
                    outcome.reply_text = fixed
                else:
                    outcome.kind = "no_reply"
                    outcome.reply_text = ""
            return outcome
        except Exception as exc:  # 顶层兜底，cog 永远拿到有效 outcome
            logger.exception("Brain runtime failed")
            outcome.status = "error"
            outcome.error = str(exc)
            return outcome
        finally:
            outcome.latency_ms = int((time.monotonic() - started) * 1000)
            logger.debug(
                "[brain] done in %dms rounds=%d kind=%s effects=%d",
                outcome.latency_ms,
                outcome.rounds,
                outcome.kind,
                len(outcome.side_effects),
            )

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    async def _run_rounds(
        self,
        agent_input: Any,
        agent_context: Any,
        search_allowed: bool,
        outcome: LiveOutcome,
    ) -> LiveOutcome:
        """原 run() 的多轮 function-calling 循环主体，拆出来给 run() 在外层接自检。"""
        ctx = BrainContext(
            agent_input=agent_input,
            agent_context=agent_context,
            search_allowed=search_allowed,
        )
        messages = self._build_messages(agent_input, agent_context)
        for round_idx in range(1, self.max_rounds + 1):
            outcome.rounds = round_idx
            response = await self.llm_client.chat_with_tools(
                messages,
                tools=self.registry.schemas(),
                tool_choice="auto",
                model=self.model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                timeout=self.timeout,
            )

            if not response.tool_calls:
                # 没有工具调用：把非空纯文本当作一次 reply。
                self._apply_text_reply(response.content, outcome)
                return outcome

            # OpenAI 协议：先回填 assistant（带 tool_calls），再为每个 call 回填 tool 结果。
            messages.append(response.message)
            terminal_call = None
            search_call = None
            for call in response.tool_calls:
                if call.name in _TERMINAL and terminal_call is None:
                    terminal_call = call
                if call.name in _CONTINUE and search_call is None:
                    search_call = call

            for call in response.tool_calls:
                tool_content = await self._execute_and_describe(call, ctx, outcome)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": tool_content,
                    }
                )

            # 终止工具优先：reply / react / stay_silent → 收尾。
            if terminal_call is not None:
                self._finalize(terminal_call, outcome)
                return outcome

            # 需要搜索：结果已喂回，进入下一轮让模型续答。
            if search_call is not None:
                continue

            # 只有副作用、没有终止、没有 search：已执行副作用，菇菇保持安静。
            return outcome

        # 轮数用尽仍未收口：保持安静（副作用已执行）。
        return outcome

    async def _check_and_fix_tone(self, draft: str, agent_input: Any) -> str:
        """二段式/卖萌词轻量自检：命中就改写，调用本身失败就原样放行（fail-open）。

        不用正则套模式——像"恋恋这是被带着环游深圳了呀"这种没有标点分隔、复述和反应
        融成一个分句的违规，规则很难稳定命中，这里改用一次极小的专用 LLM 调用做语义
        判断。调用失败（超时/网络错）直接原样返回 draft，不能让自检的不可用拖垮主回复
        链路——和 run() 顶层"永远拿到有效 outcome"的兜底哲学一致。
        """
        trigger_content = str(getattr(agent_input, "content", "") or "")
        try:
            fixed = await self.llm_client.chat(
                _build_tone_check_messages(trigger_content, draft),
                model=self.model,
                temperature=0.0,
                max_tokens=80,
                timeout=8.0,
            )
        except Exception as exc:
            logger.warning("[brain] tone check failed, fail-open: %s", exc)
            return draft
        return strip_emoji(str(fixed or "").strip())

    async def _execute_and_describe(self, call, ctx: BrainContext, outcome: LiveOutcome) -> str:
        """执行单个 tool_call 的副作用并返回喂回模型的 tool 结果文本。

        终止工具在这里不执行（留到 _finalize），只回一个占位，满足协议要求。
        """
        if call.name in _SIDE_EFFECT:
            effect = await self._run_side_effect(call, ctx)
            outcome.side_effects.append(effect)
            return effect.detail or ("ok" if effect.ok else "failed")
        if call.name in _CONTINUE:
            return await self._run_search(call, ctx)
        if call.name in _TERMINAL:
            return "noted"
        return "unknown tool"

    async def _run_side_effect(self, call, ctx: BrainContext) -> LiveSideEffect:
        if self.sink is None:
            return LiveSideEffect(type=call.name, args=call.arguments, ok=False, detail="no sink")
        handler = getattr(self.sink, call.name, None)
        if handler is None:
            return LiveSideEffect(type=call.name, args=call.arguments, ok=False, detail="no handler")
        try:
            detail = await handler(call.arguments, ctx)
            return LiveSideEffect(type=call.name, args=call.arguments, ok=True, detail=detail or "ok")
        except Exception as exc:
            logger.warning("[brain] side-effect %s failed: %s", call.name, exc)
            return LiveSideEffect(type=call.name, args=call.arguments, ok=False, detail=str(exc))

    async def _run_search(self, call, ctx: BrainContext) -> str:
        query = str(call.arguments.get("query", "")).strip()
        if not ctx.search_allowed or self.search_tool is None or not query:
            return "搜索不可用"
        try:
            result = await self.search_tool.search_for_reply(
                query, getattr(ctx.agent_input, "guild_id", 0)
            )
        except Exception as exc:
            logger.warning("[brain] search failed: %s", exc)
            return "搜索失败"
        if not getattr(result, "ok", False):
            return "没找到靠谱来源"
        return result.format_for_prompt()

    def _finalize(self, call, outcome: LiveOutcome) -> None:
        if call.name == "reply":
            self._apply_text_reply(call.arguments.get("text", ""), outcome)
        elif call.name == "react":
            emoji = str(call.arguments.get("emoji", "")).strip()
            if emoji:
                outcome.kind = "react"
                outcome.reaction = emoji
            else:
                outcome.kind = "no_reply"
        else:  # stay_silent
            outcome.kind = "no_reply"

    def _apply_text_reply(self, raw_text: Any, outcome: LiveOutcome) -> None:
        text = strip_emoji(str(raw_text or "").strip())
        text = self.post_process(text) if text else ""
        if text:
            outcome.kind = "reply"
            outcome.reply_text = text
        else:
            outcome.kind = "no_reply"

    def _build_messages(self, agent_input: Any, agent_context: Any) -> list[dict[str, Any]]:
        conversation = getattr(agent_context, "conversation", None)
        context_text = (
            conversation.format_for_prompt(max_messages=10) if conversation is not None else ""
        )
        trigger = "mention" if getattr(agent_input, "is_mentioned", False) else "ambient"
        content = getattr(agent_input, "content", "")
        speaker = getattr(agent_input, "user_name", None) or "对方"
        speaker_note = getattr(conversation, "speaker_note", "") if conversation is not None else ""
        note_line = (
            f"（你对 {speaker} 的印象：{speaker_note}）\n" if speaker_note else ""
        )
        # mention 路径天然不走 ambient_streak 的冷却/指数退避（该答的不算多嘴），但短时间
        # 内被连续 cue 很多次时还是会显得像逐条点评的解说员——这里把连续次数喂回去，
        # 超过软阈值就提示模型自己收着点，不是硬性拦截（见 MENTION_STREAK_HINT_THRESHOLD）。
        streak = int(getattr(agent_input, "mention_streak", 0) or 0)
        streak_hint = (
            f"（你已经连续被 cue/回复了 {streak} 次了，这条如果不是真需要你正面回答，"
            "优先用 react 或者 stay_silent，别继续逐条点评。）\n"
            if trigger == "mention" and streak >= MENTION_STREAK_HINT_THRESHOLD
            else ""
        )
        # 回复去抖把几条冲着她来的消息攒成一次回应时，被顶掉的那几条由这里点名，
        # 不然模型只盯着触发的这一条答，前面那条提问就石沉大海了。
        carried = [str(c) for c in (getattr(agent_input, "carried_mentions", None) or [])][:3]
        carried_hint = (
            "（刚才这几秒里还有别的消息也是冲着你来的，还没回过：\n"
            + "".join(f"- {c}\n" for c in carried)
            + "这次用一条消息一起接住，别只答最后一条。）\n"
            if trigger == "mention" and carried
            else ""
        )
        # mention 回复前有几秒延迟，触发消息后面可能已经又有人说话了，它不一定是"最新"的。
        trigger_line = (
            f"冲着你来的消息（{speaker} 说的）: {content}"
            if trigger == "mention"
            else f"最新消息: {content}"
        )
        user_prompt = (
            f"触发类型: {trigger}\n"
            f"{note_line}"
            f"{streak_hint}"
            f"{carried_hint}"
            f"{trigger_line}\n\n"
            f"{context_text}\n"
            "用工具决定你要做什么。可以组合多个工具。"
        )
        return [
            {"role": "system", "content": LIVE_BRAIN_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
