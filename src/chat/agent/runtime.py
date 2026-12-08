"""Single-agent runtime for normal chat participation.

架构概览
--------
mushBot 的消息处理管道分为五个明确的阶段，全部由本模块的 AgentRuntime 串联：

    Discord 消息
        │
        ▼
    [AgentInput]          ← 原始消息的结构化表示；@菇菇 等前缀在 cog 层剥离
        │
        ▼
    AgentContextAssembler.build()
        ├─ ContextBuilder  → 从最近 10 条聊天记录构建 ConversationContext
        ├─ MemoryRecallService → 主动召回当前用户的相关记忆片段（STM + LTM）
        └─ KnowledgeService   → 从知识库检索与当前消息相关的条目
        │
        ▼
    [AgentContext]        ← 已组装好的上下文；包含 conversation / memory / knowledge
        │
        ▼
    BrainPlanner.decide_action()
        └─ 输出 REPLY / REACT / NO_REPLY / SEARCH 四种决策之一
        │
        ▼
    AgentRuntime._handle_reply / _handle_react / _handle_search
        │
        ▼
    [AgentOutcome]        ← 最终结果（回复文字 / 表情 / 空）返回给 cog
        │
        ▼
    AgentTraceRecorder    ← 追加到本地 JSONL，不影响主流程

依赖关系（单向，无循环）：
    cog (ai_chat.py)
      └── AgentRuntime
            ├── AgentContextAssembler
            │     ├── ContextBuilder
            │     ├── MemoryRecallService
            │     └── KnowledgeService
            ├── BrainPlanner
            ├── ReplyGenerator / ReactionSelector / MoodManager
            ├── AIEngine + SessionManager
            ├── SearchToolService
            └── AgentTraceRecorder
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import Enum
import logging
import random
from typing import Any, Callable, Optional

from chat.brain.planner import ActionType, BrainPlanner, PlannerDecision
from chat.context.context_builder import BotState, ContextBuilder, ConversationContext
from chat.mood.mood_manager import MoodManager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator, ReplyStyle
from .brain import AgentBrain, BrainResult
from .brain_runtime import BrainRuntime, LiveOutcome
from .shadow_report import BrainShadowComparisonRecorder
from .trace import AgentTrace, AgentTraceRecorder
from services.ai_engine import AIEngine
from services.memory_recall import MemoryRecallService
from services.search_tool import SearchToolService
from services.session_manager import SessionManager
from services.chronicle_service import ChronicleService
from services.knowledge_v2 import KnowledgeService

logger = logging.getLogger("agent_runtime")


# ---------------------------------------------------------------------------
# 辅助上下文管理器
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _maybe_typing(typing_fn: Optional[Callable[[], Any]]):
    """可选地激活 Discord "正在输入" 状态的异步上下文管理器。

    设计意图
    --------
    cog 层把 ``message.channel.typing`` 传进来；对于不需要显示输入状态的场景
    （测试、no_reply 决策等）直接传 None，此函数退化为空 context manager，
    保持调用侧代码统一，不需要 if/else 分支。

    Args:
        typing_fn: 无参可调用对象，调用后返回异步 context manager（Discord typing()）；
                   或 None（跳过 typing 激活）。
    """
    if typing_fn is not None:
        async with typing_fn():   # 激活 Discord 频道的 "正在输入…" 指示器
            yield
    else:
        yield                     # 什么都不做，仅作透明占位


# ---------------------------------------------------------------------------
# 数据传输对象（DTO）
# ---------------------------------------------------------------------------

class AgentOutcomeKind(str, Enum):
    """Agent 一次处理的最终结果类型。

    REPLY    - 生成了文字回复，cog 应发送给频道
    REACT    - 只需对消息添加表情回应（reaction），不发文字
    NO_REPLY - 本次决定保持沉默
    FAILED   - 运行时出现未预期异常，供 cog 决定是否降级处理
    """
    REPLY    = "reply"
    REACT    = "react"
    NO_REPLY = "no_reply"
    FAILED   = "failed"


@dataclass
class AgentInput:
    """来自 cog 的一次完整消息事件，经过预处理的原始输入。

    字段说明
    --------
    guild_id / channel_id / user_id / bot_user_id
        Discord Snowflake ID，用于数据库隔离与权限判断。

    content
        消息正文，已由 cog 完成预处理（例如剥离 "@菇菇 " 前缀）。

    is_mentioned
        是否直接 @ 了 Bot。True 时 BrainPlanner 会强制回复，
        且 ambient 延迟不生效。

    has_image / has_link
        BrainPlanner fallback 规则和表情选择会用到，减少不必要的 LLM 调用。

    message_length
        原始消息字符长度，用于 reply_generator 的风格选择（长消息→更详细回复）。

    trigger_type
        "ambient"（旁听触发）或 "mention"（@ 触发），写入 trace 用于分析。

    mention_streak
        当前频道"连续被 @ /回复触发回复"的次数（由 ai_chat 维护，ambient 触发恒为 0）。
        喂给 brain_runtime，超过软阈值时在 prompt 里提示模型该收着点——
        mention 路径天然不走 ambient_streak 的冷却/指数退避，这是给它配的平行信号。

    carried_mentions
        同一频道里刚被本条顶掉、还没回应过的其他 mention（"说话人: 内容"），
        由 ai_chat 的回复去抖填入，brain_runtime 会提示模型一起回应。
    """
    guild_id: int
    channel_id: int
    user_id: int
    bot_user_id: int
    content: str
    message_id: int = 0          # 原消息 id，brain 的 schedule_followup 用它跨路径去重
    guild_name: Optional[str] = None
    channel_name: Optional[str] = None
    user_name: Optional[str] = None
    is_mentioned: bool = False
    has_image: bool = False
    has_link: bool = False
    message_length: int = 0
    trigger_type: str = "ambient"
    mention_streak: int = 0
    carried_mentions: list[str] = field(default_factory=list)


@dataclass
class AgentDecision:
    """BrainPlanner 决策的运行时表示，从 PlannerDecision 转换而来。

    为什么不直接用 PlannerDecision？
    --------------------------------
    PlannerDecision 属于 brain 层的内部 DTO；AgentDecision 是 agent 层的
    内部 DTO，解耦两层的表示形式，方便未来各自扩展而无需修改对方。

    字段说明
    --------
    action      - 对应 ActionType 枚举（REPLY / REACT / NO_REPLY / SEARCH）。
    reasoning   - 人类可读的决策原因，写入 trace 便于 debug。
    confidence  - 置信度 0.0–1.0，LLM 决策约 0.8，fallback 规则 0.3–1.0。
    tool_query  - SEARCH 决策时 planner 给出的搜索查询词；其他决策为空字符串。
    """
    action: ActionType
    reasoning: str
    confidence: float = 0.0
    tool_query: str = ""

    @classmethod
    def from_planner(cls, decision: PlannerDecision) -> "AgentDecision":
        """从 BrainPlanner 的输出 DTO 转换而来。"""
        return cls(
            action=decision.action,
            reasoning=decision.reasoning,
            confidence=decision.confidence,
            tool_query=decision.tool_query,
        )


@dataclass
class AgentContext:
    """组装完毕、可直接交给 planner 和 reply generator 的上下文快照。

    字段说明
    --------
    conversation
        由 ContextBuilder 从最近消息记录构建的 ConversationContext，
        包含 recent_messages / bot_state / memory_snippets / knowledge_snippets。

    memory_snippets
        MemoryRecallService 检索到的记忆文本列表，同时也写入了
        conversation.memory_snippets（两处保持一致，方便 trace 层独立读取）。

    knowledge_snippets
        KnowledgeService 检索到的知识条目文本，格式化后可直接嵌入 prompt。

    active_memory_recall / knowledge_retrieval_enabled
        记录本次构建时哪些检索功能是开启的，写入 trace 便于 debug。

    context_errors
        {"memory": "...", "knowledge": "..."} 格式；检索失败时记录异常信息，
        不阻断主流程（宁可用空上下文回复，也不让整个请求失败）。
    """
    conversation: ConversationContext
    memory_snippets: list[str] = field(default_factory=list)
    knowledge_snippets: list[str] = field(default_factory=list)
    chronicle_snippets: list[str] = field(default_factory=list)
    active_memory_recall: bool = True
    knowledge_retrieval_enabled: bool = True
    context_errors: dict[str, str] = field(default_factory=dict)


@dataclass
class AgentOutcome:
    """一次 handle_message 调用的最终结果，返回给 cog 层执行。

    字段说明
    --------
    kind          - 结果类型（见 AgentOutcomeKind）。
    reply_text    - REPLY 类型时的回复文字；其他类型为空字符串。
    reaction      - REACT 类型时的表情字符（如 "👍"）；其他类型为空字符串。
    should_send   - cog 层以此决定是否实际发送消息/表情；FAILED 和 NO_REPLY 为 False。
    failure_reason - FAILED 类型时的异常信息。
    decision      - 产生本次结果的决策对象，可为 None（异常发生在 planner 之前）。
    """
    kind: AgentOutcomeKind
    reply_text: str = ""
    reaction: str = ""
    should_send: bool = False
    failure_reason: str = ""
    decision: Optional[AgentDecision] = None

    @classmethod
    def no_reply(cls, decision: Optional[AgentDecision] = None) -> "AgentOutcome":
        """便捷构造方法：生成一个"保持沉默"的 outcome。"""
        return cls(kind=AgentOutcomeKind.NO_REPLY, decision=decision)


# ---------------------------------------------------------------------------
# 上下文组装器
# ---------------------------------------------------------------------------

class AgentContextAssembler:
    """在每次消息事件前，将历史消息、记忆、知识组装成完整上下文。

    职责边界
    --------
    - 只负责「组装」，不做任何决策或生成。
    - 所有检索操作（memory / knowledge）均容错：失败时记录 context_errors
      并返回空列表，绝不向上抛异常。
    - 负责将 agent_input.content（已处理的文本）写回到 conversation 最后一条
      消息，确保后续 planner / reply pipeline 看到的是预处理后的版本。

    构造参数
    --------
    context_builder       - 将消息历史元组列表转换为 ConversationContext 的低层组件。
    memory_recall_service - 主动记忆召回服务；None 则跳过记忆检索。
    knowledge_service     - 知识库检索服务；None 则跳过知识检索。
    chronicle_service     - 大事记检索服务；None 则跳过大事记检索。
    active_memory_recall  - 全局开关，对应 Config.active_memory_recall。
    memory_recall_limit   - 单次最多召回的记忆条数，对应 Config.memory_recall_limit。
    """

    def __init__(
        self,
        context_builder: ContextBuilder,
        *,
        memory_recall_service: Optional[MemoryRecallService] = None,
        knowledge_service: Optional[KnowledgeService] = None,
        chronicle_service: Optional[ChronicleService] = None,
        member_dossier_service: Any = None,
        active_memory_recall: bool = True,
        memory_recall_limit: int = 3,
    ) -> None:
        self.context_builder = context_builder
        self.memory_recall_service = memory_recall_service
        self.knowledge_service = knowledge_service
        self.chronicle_service = chronicle_service
        self.member_dossier_service = member_dossier_service
        self.active_memory_recall = active_memory_recall
        self.memory_recall_limit = memory_recall_limit

    async def build(
        self,
        agent_input: AgentInput,
        recent_messages: list[tuple],
        bot_state: BotState,
    ) -> AgentContext:
        """组装一次完整的 AgentContext。

        执行顺序（依次、可并行化但目前串行）：
            1. 从 recent_messages 构建 ConversationContext（同步，很快）
            2. 修正最后一条消息的 content（@mention 剥离后的版本）
            3. 主动记忆召回（异步，可能查 MongoDB）
            4. 知识库检索（异步，可能查 MongoDB）

        Args:
            agent_input:      当前消息的结构化输入。
            recent_messages:  数据库返回的消息历史元组列表（最多取最后 10 条）。
            bot_state:        当前 guild 的机器人状态（心情 / 冷却 / 最近发言等）。

        Returns:
            AgentContext，任何检索失败都会降级为空列表，不会抛出异常。
        """
        # --- 步骤 1：从历史消息构建对话上下文 ---
        # 只取最近 10 条，避免 prompt 过长；ContextBuilder 负责格式化
        window = recent_messages[-10:]
        conversation = self.context_builder.build_from_message_data(
            message_data=window,
            bot_state=bot_state,
            bot_user_id=agent_input.bot_user_id,
            guild_name=agent_input.guild_name,
            channel_name=agent_input.channel_name,
        )

        # --- 步骤 2：用预处理后的 content 覆写触发消息 ---
        # 数据库里存的是原始消息（含 "@菇菇"），但 agent_input.content 已经剥离了
        # @ 前缀。planner 和 reply generator 都应该看去掉 @ 之后的文本，否则
        # LLM 会在 prompt 里看到 "@菇菇 你好吗" 而不是 "你好吗"。
        # 但注意：图片描述会在 cog 层以 "[图：...]" 追加到 recent_messages。
        # 覆写时必须保留这个视觉缓存，否则 planner 会以为自己看不到图。
        # 触发消息不一定是最后一条：mention 回复前有几秒延迟，这期间别人说的话会排在
        # 它后面——按 message_id 找，别把别人那条的内容盖成触发消息的内容。
        trigger_index = self._trigger_index(window, agent_input.message_id)
        if trigger_index is not None:
            conversation.recent_messages[trigger_index].content = self._merge_visual_context(
                agent_input.content,
                conversation.recent_messages[trigger_index].content,
            )

        context_errors: dict[str, str] = {}

        # --- 步骤 3：主动记忆召回 ---
        # 用当前消息内容作为 query，从 STM（内存缓存）+ LTM（MongoDB）里
        # 检索与当前说话人相关的历史记忆片段，注入到 conversation.memory_snippets。
        memory_snippets: list[str] = []
        if self.active_memory_recall and self.memory_recall_service:
            try:
                memory_snippets = await self.memory_recall_service.retrieve(
                    query=agent_input.content,
                    user_id=agent_input.user_id,
                    guild_id=agent_input.guild_id,
                    channel_id=agent_input.channel_id,
                    limit=self.memory_recall_limit,
                )
                conversation.memory_snippets = memory_snippets  # 同步写入 conversation
            except Exception as exc:
                logger.warning("Memory recall failed: %s", exc)
                context_errors["memory"] = str(exc)  # 降级：记录错误，继续正常流程

        # --- 步骤 4：知识库检索 ---
        # 从结构化知识条目中检索与当前消息相关的内容，注入到 prompt 的「知识」部分。
        # 与记忆不同：知识是客观条目（如游戏攻略），记忆是对用户过去言论的主观记录。
        knowledge_snippets: list[str] = []
        if self.knowledge_service:
            try:
                snippets = await self.knowledge_service.retrieve(
                    agent_input.content,
                    agent_input.guild_id,
                    limit=3,
                )
                # format_for_prompt() 将结构化知识条目转为可直接嵌入 prompt 的纯文本
                knowledge_snippets = [snippet.format_for_prompt() for snippet in snippets]
                conversation.knowledge_snippets = knowledge_snippets
            except Exception as exc:
                logger.warning("Knowledge retrieval failed: %s", exc)
                context_errors["knowledge"] = str(exc)  # 同上，降级处理

        # --- 步骤 5：大事记检索 ---
        # 从 chronicle_events 集合检索与当前消息相关的历史事件（人名/关键词匹配）。
        chronicle_snippets: list[str] = []
        if self.chronicle_service:
            try:
                chronicle_snippets = await self.chronicle_service.retrieve(
                    agent_input.content,
                    agent_input.guild_id,
                    limit=2,
                )
                conversation.chronicle_snippets = chronicle_snippets
            except Exception as exc:
                logger.warning("Chronicle retrieval failed: %s", exc)
                context_errors["chronicle"] = str(exc)

        # --- 步骤 6：当前说话人的群友档案印象 ---
        # 取菇菇对这个人的一句话印象（member dossier），注入 conversation.speaker_note，
        # 让 brain 回复时带着"它怎么看这个人"。印象太薄会被服务端 confidence 门挡掉。
        if self.member_dossier_service:
            try:
                note = await self.member_dossier_service.get_one_liner(
                    agent_input.guild_id, agent_input.user_id
                )
                if note:
                    conversation.speaker_note = note
            except Exception as exc:
                logger.warning("Dossier note lookup failed: %s", exc)
                context_errors["dossier"] = str(exc)

        return AgentContext(
            conversation=conversation,
            memory_snippets=memory_snippets,
            knowledge_snippets=knowledge_snippets,
            chronicle_snippets=chronicle_snippets,
            active_memory_recall=self.active_memory_recall,
            knowledge_retrieval_enabled=self.knowledge_service is not None,
            context_errors=context_errors,
        )

    @staticmethod
    def _trigger_index(window: list[tuple], message_id: int) -> Optional[int]:
        """触发消息在 window 里的下标；不在窗口里返回 None（不覆写任何一条）。

        没有 message_id、或记录里拿不到消息 id（旧调用方 / 测试替身）时退回最后一条。
        """
        if not window:
            return None
        ids = [getattr(record[5], "id", None) for record in window]
        if message_id and any(i is not None for i in ids):
            for index in range(len(ids) - 1, -1, -1):
                if ids[index] == message_id:
                    return index
            return None
        return len(window) - 1

    @staticmethod
    def _merge_visual_context(current_content: str, stored_content: str) -> str:
        """Preserve cached "[图：...]" descriptions when normalizing mention text."""
        marker = "[图："
        if marker not in stored_content or marker in current_content:
            return current_content
        start = stored_content.find(marker)
        end = stored_content.find("]", start)
        if end == -1:
            visual_context = stored_content[start:]
        else:
            visual_context = stored_content[start : end + 1]
        return f"{current_content} {visual_context}".strip()


# ---------------------------------------------------------------------------
# 核心运行时
# ---------------------------------------------------------------------------

class AgentRuntime:
    """协调消息处理全流程的中央运行时。

    设计原则
    --------
    1. **单一入口**：所有消息事件（ambient / mention）都走 ``handle_message()``，
       cog 层不需要知道内部有几个分支。

    2. **失败安全**：handle_message 内部有顶层 try/except，任何未预期异常
       都转换为 AgentOutcome(FAILED)，cog 层永远能拿到一个有效的 outcome。

    3. **可观测性**：无论成功失败，finally 块都会写入 trace，便于离线分析。

    4. **行为参数化**：typing_fn / ambient_reply_delay_range 等"行为"参数从外部
       注入，runtime 本身不持有 Discord 对象，便于单元测试。

    构造参数（均为 keyword-only）
    ----------------------------
    context_assembler         - 负责上下文组装（见 AgentContextAssembler）。
    planner                   - BrainPlanner，决定采取什么行动。
    ai_engine                 - 封装 LLM 调用的底层引擎。
    session_manager           - 管理每个 guild 的对话会话（用于 mention 回复）。
    reply_generator           - 根据风格生成 reply prompt。
    reaction_selector         - 选择最合适的表情 reaction。
    mood_manager              - 读取/影响 Bot 当前心情。
    search_tool_service       - 临时搜索工具（不写入知识库）；None 则 SEARCH 退化为 REPLY。
        trace_recorder            - JSONL trace 写入器；None 则跳过 trace。
    shadow_brain              - Phase 1 影子 Brain；只记录对比，不执行发送。
    shadow_comparison_recorder - 本地 markdown 对比写入器；None 则不跑 shadow。
    search_action_enabled     - 全局开关：是否允许 SEARCH 决策。
    search_action_only_mentioned - True 时只有 @ 触发的消息才允许搜索。
    post_process_reply        - 回复文字的后处理钩子（如过滤、截断）；默认恒等函数。
    ambient_reply_delay_range - 旁听消息（非 @）的回复前随机等待时间范围（秒）。
                                设为 (0, 0) 可在测试中禁用延迟。
    """

    def __init__(
        self,
        *,
        context_assembler: AgentContextAssembler,
        planner: BrainPlanner,
        ai_engine: AIEngine,
        session_manager: SessionManager,
        reply_generator: ReplyGenerator,
        reaction_selector: ReactionSelector,
        mood_manager: MoodManager,
        search_tool_service: Optional[SearchToolService] = None,
        trace_recorder: Optional[AgentTraceRecorder] = None,
        shadow_brain: Optional[AgentBrain] = None,
        shadow_comparison_recorder: Optional[BrainShadowComparisonRecorder] = None,
        brain_runtime: Optional["BrainRuntime"] = None,
        brain_mode: str = "shadow",
        search_action_enabled: bool = False,
        search_action_only_mentioned: bool = False,
        post_process_reply=None,
        ambient_reply_delay_range: tuple[float, float] = (2.0, 5.0),
    ) -> None:
        self.context_assembler = context_assembler
        self.planner = planner
        self.ai_engine = ai_engine
        self.session_manager = session_manager
        self.reply_generator = reply_generator
        self.reaction_selector = reaction_selector
        self.mood_manager = mood_manager
        self.search_tool_service = search_tool_service
        self.trace_recorder = trace_recorder
        self.shadow_brain = shadow_brain
        self.shadow_comparison_recorder = shadow_comparison_recorder
        # Phase 2：live 模式下由 brain_runtime 接管发送决策（取代 planner）
        self.brain_runtime = brain_runtime
        self.brain_mode = brain_mode
        self.search_action_enabled = search_action_enabled
        self.search_action_only_mentioned = search_action_only_mentioned
        # 允许外部传入 None，内部用恒等函数兜底，调用侧不需要 if/else
        self.post_process_reply = post_process_reply or (lambda text: text)
        self.ambient_reply_delay_range = ambient_reply_delay_range

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------

    async def handle_message(
        self,
        agent_input: AgentInput,
        *,
        recent_messages: list[tuple],
        bot_state: BotState,
        typing_fn: Optional[Callable[[], Any]] = None,
    ) -> AgentOutcome:
        """处理一条消息事件，返回 Bot 应当执行的 outcome。

        完整执行流程：
            1. 评估本次是否允许搜索（_search_allowed）
            2. 组装上下文（AgentContextAssembler.build）
            3. Planner 决策（BrainPlanner.decide_action）
            4. 根据决策分发到 _handle_react / _handle_reply / _handle_search
               - 非 @ 消息在步骤 4 之前插入随机"思考延迟"
               - 回复期间激活 Discord typing 指示器
            5. finally：无论成功失败都写 trace

        Args:
            agent_input:     当前消息的结构化输入（@ 前缀已剥离）。
            recent_messages: 从 MongoDB 取出的最近消息历史元组列表。
            bot_state:       当前 guild 的 Bot 状态快照。
            typing_fn:       ``message.channel.typing``；测试时传 None 跳过。

        Returns:
            AgentOutcome。cog 层根据 outcome.kind 和 outcome.should_send 决定后续操作。
        """
        # 这三个变量在 finally 块中用到，必须提前声明以防 try 块内提前抛异常
        agent_context: Optional[AgentContext] = None
        decision: Optional[AgentDecision] = None
        search_result = None
        outcome: Optional[AgentOutcome] = None

        # 在上下文组装前就计算搜索权限，避免在 planner 调用时重复判断
        search_allowed = self._search_allowed(agent_input)

        try:
            # --- 阶段 1：组装上下文（记忆 + 知识 + 历史对话）---
            agent_context = await self.context_assembler.build(
                agent_input,
                recent_messages,
                bot_state,
            )

            if self.brain_mode == "live" and self.brain_runtime is not None:
                # === Phase 2 live：brain 用工具决定并产出，取代 planner。 ===
                # 副作用（followup/remember）在 brain 循环内执行；reply/react 仍由
                # cog 经 _claim_reply 发送。typing 在 brain 思考期间激活——
                # 但只在被 @ 时激活：这一轮"决定要不要说话"和"把话生成出来"
                # 是同一次 LLM 调用，没法像 legacy 那样先决策、确定要回复了
                # 再开始显示 typing。ambient 消息大多数时候最终是 stay_silent，
                # 如果全程显示 typing，群友看到的就是"正在输入…"然后什么都没发——
                # 这正是本群玩梗吐槽的"an empty soul is typing"。@ 消息则不同，
                # 几乎总会有回复，提前显示 typing 符合预期，不算这个问题。
                effective_typing_fn = typing_fn if agent_input.is_mentioned else None
                async with _maybe_typing(effective_typing_fn):
                    outcome, decision = await self._run_brain_live(
                        agent_input, agent_context, search_allowed
                    )
            else:
                # --- 阶段 2：Planner 决策（legacy/shadow）---
                planner_decision = await self.planner.decide_action(
                    context=agent_context.conversation,
                    is_mentioned=agent_input.is_mentioned,
                    fallback_enabled=True,
                    search_allowed=search_allowed,
                )
                decision = AgentDecision.from_planner(planner_decision)

                # --- 阶段 3：根据决策执行动作 ---
                if planner_decision.should_react():
                    outcome = self._handle_react(agent_input, decision)
                elif planner_decision.should_reply() or planner_decision.should_search():
                    # 旁听消息（非 @）回复前加随机"思考延迟"，@ 不加。
                    if not agent_input.is_mentioned:
                        lo, hi = self.ambient_reply_delay_range
                        if hi > 0:
                            delay = random.uniform(lo, hi)
                            logger.debug("[THINKING] delay %.1fs before reply", delay)
                            await asyncio.sleep(delay)
                    async with _maybe_typing(typing_fn):
                        if planner_decision.should_search() and search_allowed:
                            outcome, search_result = await self._handle_search(
                                agent_input, agent_context, decision
                            )
                        else:
                            outcome = await self._handle_reply(agent_input, agent_context, decision)
                else:
                    outcome = AgentOutcome.no_reply(decision)

        except Exception as exc:
            # 顶层兜底：任何未预期异常都包装为 FAILED outcome，cog 层不会崩溃
            logger.exception("Agent runtime failed")
            outcome = AgentOutcome(
                kind=AgentOutcomeKind.FAILED,
                failure_reason=str(exc),
                decision=decision,  # 可能为 None（如果异常发生在 planner 之前）
            )
        finally:
            # 无论成功失败都记录 trace；trace 写入自身失败时会静默 warning，不再次抛异常
            if outcome:
                legacy_trace = self._record_trace(
                    agent_input, bot_state, agent_context, decision, search_result, outcome
                )
                # live 模式 brain 已是主控，无需再跑影子对比（避免 brain-vs-brain）
                if legacy_trace and agent_context and self.brain_mode != "live":
                    self._schedule_shadow_comparison(
                        agent_input,
                        agent_context,
                        legacy_trace.to_dict(),
                    )

        return outcome

    async def _run_brain_live(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        search_allowed: bool,
    ) -> tuple[AgentOutcome, AgentDecision]:
        """Phase 2 live：跑 brain_runtime 循环，把 LiveOutcome 转成 AgentOutcome。

        brain 内部已执行副作用（followup/remember）；这里只把"要发什么"转成 cog 认识的
        AgentOutcome（cog 再经 _claim_reply 发送）。同时合成一个 AgentDecision 供 trace。
        """
        live = await self.brain_runtime.run(
            agent_input, agent_context, search_allowed=search_allowed
        )
        return self._live_to_outcome(live)

    @staticmethod
    def _live_to_outcome(live: LiveOutcome) -> tuple[AgentOutcome, AgentDecision]:
        effects = ",".join(e.type for e in live.side_effects)
        if live.kind == "reply" and live.reply_text:
            action, kind = ActionType.REPLY, AgentOutcomeKind.REPLY
            outcome = AgentOutcome(kind=kind, reply_text=live.reply_text, should_send=True)
        elif live.kind == "react" and live.reaction:
            action, kind = ActionType.REACT, AgentOutcomeKind.REACT
            outcome = AgentOutcome(kind=kind, reaction=live.reaction, should_send=True)
        else:
            action = ActionType.NO_REPLY
            outcome = AgentOutcome.no_reply()
        reasoning = f"brain live ({live.rounds}轮, {live.latency_ms}ms)" + (
            f" +{effects}" if effects else ""
        )
        if live.status != "ok":
            reasoning += f" [error: {live.error}]"
        decision = AgentDecision(action=action, reasoning=reasoning, confidence=1.0)
        outcome.decision = decision
        return outcome, decision

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------

    def _search_allowed(self, agent_input: AgentInput) -> bool:
        """计算本次消息是否允许触发搜索动作。

        两个条件必须同时满足：
        1. 全局搜索功能已开启（search_action_enabled = True）
        2. 如果配置了"仅 mention 时才搜"，则当前消息必须是 @ 触发的

        这个值会作为权威标志传给 BrainPlanner，planner 内部不再有独立的 search_enabled。
        """
        return self.search_action_enabled and (
            agent_input.is_mentioned or not self.search_action_only_mentioned
        )

    def _record_trace(
        self,
        agent_input: AgentInput,
        bot_state: BotState,
        agent_context: Optional[AgentContext],
        decision: Optional[AgentDecision],
        search_result,
        outcome: AgentOutcome,
    ) -> AgentTrace:
        """将本次处理的关键信息序列化为 AgentTrace 并写入 JSONL。

        设计说明
        --------
        - trace_recorder 为 None 时直接返回，不影响主流程。
        - 每个字段均有 None 防御（agent_context / decision 可能在异常时为 None）。
        - AgentTraceRecorder 内部会截断过长字段，不会无限膨胀日志文件。
        - 搜索结果用 getattr 访问，因为 search_result 没有固定类型约束。
        """
        # 安全地从 agent_context 里拿 conversation，可能为 None（异常情况）
        conversation = agent_context.conversation if agent_context else None
        recent_messages = conversation.recent_messages if conversation else []
        latest = recent_messages[-1] if recent_messages else None  # 取最新一条消息用于摘要

        trace = AgentTrace(
            trigger_type=agent_input.trigger_type,
            # input：记录消息本身的元数据
            input={
                "guild_id": agent_input.guild_id,
                "channel_id": agent_input.channel_id,
                "user_id": agent_input.user_id,
                "content": agent_input.content,
                "is_mentioned": agent_input.is_mentioned,
                "has_image": agent_input.has_image,
                "has_link": agent_input.has_link,
                "message_length": agent_input.message_length,
            },
            # context_summary：记录处理时的环境快照
            context_summary={
                "guild_name": agent_input.guild_name,
                "channel_name": agent_input.channel_name,
                "recent_message_count": len(recent_messages),
                "latest_message": latest.content if latest else "",
                "bot_state": {
                    "mood": bot_state.mood,
                    "bot_focus_count": bot_state.bot_focus_count,
                    "last_reply_time": bot_state.last_reply_time,
                    "cooldown_count": bot_state.cooldown_count,
                    "recent_joke": bot_state.recent_joke,
                },
            },
            memory_snippets=agent_context.memory_snippets if agent_context else [],
            knowledge_snippets=agent_context.knowledge_snippets if agent_context else [],
            context_errors=agent_context.context_errors if agent_context else {},
            # decision：记录 planner 的决策及其原因
            decision={
                "action": decision.action.value,
                "reasoning": decision.reasoning,
                "confidence": decision.confidence,
                "tool_query": decision.tool_query,
            }
            if decision
            else {},
            # search：记录本次搜索的结果（如果有的话）
            search={
                "query": getattr(search_result, "query", ""),
                "ok": bool(getattr(search_result, "ok", False)) if search_result else False,
                "summary": getattr(search_result, "summary", ""),
                "sources": getattr(search_result, "sources", []),
                "failed_reason": getattr(search_result, "failed_reason", ""),
            }
            if search_result
            else {},
            # outcome：记录最终执行结果
            outcome={
                "kind": outcome.kind.value,
                "should_send": outcome.should_send,
                "reply_text": outcome.reply_text,
                "reaction": outcome.reaction,
                "failure_reason": outcome.failure_reason,
            },
        )
        if self.trace_recorder:
            try:
                self.trace_recorder.record(trace)
            except Exception as exc:
                # trace 写入失败不应该影响 Bot 行为，静默 warning 即可
                logger.warning("Agent trace recorder failed: %s", exc)
        return trace

    def _schedule_shadow_comparison(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        legacy_trace: dict[str, Any],
    ) -> None:
        """Run Phase 1 shadow brain in the background and append a local comparison."""
        if not self.shadow_brain or not self.shadow_comparison_recorder:
            return
        try:
            asyncio.create_task(
                self._run_shadow_comparison(agent_input, agent_context, legacy_trace)
            )
        except RuntimeError as exc:
            logger.warning("Could not schedule shadow brain comparison: %s", exc)

    async def _run_shadow_comparison(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        legacy_trace: dict[str, Any],
    ) -> None:
        try:
            shadow = await self.shadow_brain.run_shadow(agent_input, agent_context)
        except Exception as exc:
            shadow = BrainResult(status="error", error=str(exc))

        try:
            self.shadow_comparison_recorder.record(legacy_trace, shadow)
        except Exception as exc:
            logger.warning("Shadow comparison recorder failed: %s", exc)

    async def _handle_reply(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        decision: AgentDecision,
    ) -> AgentOutcome:
        """标准 REPLY 路径：根据现有上下文选择回复风格并生成文字。

        风格选择逻辑在 ReplyGenerator.select_style 里，主要考量：
        - Bot 当前心情（来自 mood_manager）
        - 消息是否含图片（图片 → 评论风格）
        - 消息长度（长消息 → 更详细回复）
        """
        mood_state = self.mood_manager.get_mood_state(agent_input.guild_id)
        style = self.reply_generator.select_style(
            context=agent_context.conversation,
            bot_mood=mood_state.current_mood,
            message_has_image=agent_input.has_image,
            message_length=agent_input.message_length,
        )
        reply = await self._generate_reply(agent_input, agent_context.conversation, style)
        return AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text=reply,
            should_send=bool(reply),   # 空字符串不发送（LLM 可能返回空）
            decision=decision,
        )

    async def _handle_search(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        decision: AgentDecision,
    ) -> tuple[AgentOutcome, object]:
        """SEARCH 路径：先搜索网络，将结果注入上下文，再生成回复。

        执行步骤：
            1. 调用 SearchToolService.search_for_reply，返回 SearchToolResult
            2a. 若搜索失败 → ambient 场景静默；mention 场景简短告知
            2b. 若搜索成功 → 将结果 format_for_prompt() 追加到 knowledge_snippets
                           → 以 ENGAGED 风格生成回复（话题性强，应该积极参与）

        注意
        ----
        search_tool_service 为 None 时（未配置），自动降级为普通 REPLY 路径。
        search_result 和 outcome 一起返回，供 _record_trace 记录搜索细节。
        """
        if not self.search_tool_service:
            # 搜索服务未配置，降级为普通回复，search_result = None
            return await self._handle_reply(agent_input, agent_context, decision), None

        # 优先使用 planner 给出的 tool_query（planner 已经从消息中提取了关键词），
        # fallback 到原始消息内容
        result = await self.search_tool_service.search_for_reply(
            decision.tool_query or agent_input.content,
            agent_input.guild_id,
        )

        if not result.ok:
            # 旁听触发的搜索失败不应暴露到群聊里；保留 trace 方便事后排查。
            if not agent_input.is_mentioned:
                return AgentOutcome.no_reply(decision), result

            # 直接 @ 菇菇时用户在等待答案，可以简短说明找不到。
            return (
                AgentOutcome(
                    kind=AgentOutcomeKind.REPLY,
                    reply_text="没找到靠谱来源（",
                    should_send=True,
                    decision=decision,
                ),
                result,
            )

        # 搜索成功：将搜索摘要作为额外知识条目追加（不覆盖原有知识）
        agent_context.conversation.knowledge_snippets = [
            *(agent_context.conversation.knowledge_snippets or []),
            result.format_for_prompt(),  # 格式：「搜索「xxx」: 摘要 来源：...」
        ]
        # 用 ENGAGED 风格生成回复：搜到新鲜信息，应该积极表达
        reply = await self._generate_reply(
            agent_input,
            agent_context.conversation,
            ReplyStyle.ENGAGED,
        )
        return (
            AgentOutcome(
                kind=AgentOutcomeKind.REPLY,
                reply_text=reply,
                should_send=bool(reply),
                decision=decision,
            ),
            result,
        )

    def _handle_react(self, agent_input: AgentInput, decision: AgentDecision) -> AgentOutcome:
        """REACT 路径：选择一个表情 emoji 添加为消息的 reaction，不发文字。

        适合场景：对方发了一张图、一个表情包、或者很短的感叹消息时，
        用 reaction 代替文字回复，更自然也更省 token。

        表情选择逻辑考虑：当前 Bot 心情 / 消息情感倾向 / 消息是否含图片或链接 / 是否是问句。
        """
        mood_state = self.mood_manager.get_mood_state(agent_input.guild_id)
        sentiment = self.mood_manager.analyze_message_sentiment(agent_input.content)
        choice = self.reaction_selector.select_reaction(
            message_content=agent_input.content,
            sentiment=sentiment,
            has_image=agent_input.has_image,
            has_link=agent_input.has_link,
            bot_mood=mood_state.current_mood,
            is_question="?" in agent_input.content or "？" in agent_input.content,
        )
        return AgentOutcome(
            kind=AgentOutcomeKind.REACT,
            reaction=choice.emoji,
            should_send=True,   # reaction 总是发送（selector 保证返回有效 emoji）
            decision=decision,
        )

    async def _generate_reply(
        self,
        agent_input: AgentInput,
        conversation: ConversationContext,
        style: ReplyStyle,
    ) -> str:
        """调用 AI 引擎生成回复文字，并更新会话状态。

        两条路径
        --------
        @ 触发（is_mentioned=True）：
            - 使用专用的 mention prompt（含"被 @ 了"的上下文说明）
            - 通过 session_manager 维护对话历史（用于连续对话）
            - 适合较长的来回交流

        旁听触发（is_mentioned=False）：
            - 使用 reply_generator 根据风格生成的 prompt
            - 同样维护 session，但 prompt 内容更「随意插话」

        两条路径都经过 post_process_reply 后处理（如过滤敏感词、截断超长回复）。
        """
        mood_state = self.mood_manager.get_mood_state(agent_input.guild_id)

        if agent_input.is_mentioned:
            # @ 路径：构建专用 mention prompt，包含近 8 条消息和 @ 的说明
            prompt = self._build_mention_reply_prompt(agent_input, conversation)
            session = await self.session_manager.get_session_async(agent_input.guild_id)
            reply = await self.ai_engine.generate_reply(prompt, session=session)
            # 将本次对话写回 session，维护多轮上下文
            await self.session_manager.save_session_async(agent_input.guild_id, session)
            return self.post_process_reply(reply)

        # 旁听路径：reply_generator 根据风格选择合适的 prompt 模板
        prompt = self.reply_generator.generate_prompt(
            context=conversation,
            style=style,
            bot_mood=mood_state.current_mood,
            has_image=agent_input.has_image,
        )
        session = await self.session_manager.get_session_async(agent_input.guild_id)
        reply = await self.ai_engine.generate_reply(prompt, session=session)
        await self.session_manager.save_session_async(agent_input.guild_id, session)
        return self.post_process_reply(reply)

    def _build_mention_reply_prompt(
        self,
        agent_input: AgentInput,
        conversation: ConversationContext,
    ) -> str:
        """为 @ 触发的消息构建专用 prompt。

        格式说明：
            {最近 8 条消息的格式化文本}
            有人 @ 你说：{消息正文（已剥离 @ 前缀）}

            （like 普通群友一样直接回应的指令...）

        约束说明：
        - "15字内" 避免 Bot 在被 @ 时突然变成长篇大论
        - "自然地说记忆/知识" 防止 Bot 用"根据我的记忆..."这种奇怪语气
        - "不要装高冷或装没看见" 是对早期版本回避行为的修正
        """
        image_context = self._current_image_context(conversation)
        return (
            f"{conversation.format_for_prompt(max_messages=8)}\n"
            f"有人 @ 你说：{agent_input.content}\n\n"
            f"{image_context}"
            "（像普通群友一样直接回应，15字内。不要装高冷或装没看见，要直接回应内容。"
            "如果用了记忆或知识，要自然地说，不要像在读档案。）"
        )

    @staticmethod
    def _current_image_context(conversation: ConversationContext) -> str:
        if not conversation.recent_messages:
            return ""
        content = conversation.recent_messages[-1].content
        marker = "[图："
        start = content.find(marker)
        if start == -1:
            return ""
        end = content.find("]", start)
        if end == -1:
            desc = content[start + len(marker) :]
        else:
            desc = content[start + len(marker) : end]
        desc = desc.strip()
        if not desc:
            return ""
        return f"这条消息的图片内容：{desc}\n\n"
