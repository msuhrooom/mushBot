"""Brain Planner - Decides WHEN and HOW the bot should respond.

职责
----
BrainPlanner 是整个 agent 架构的"决策大脑"：在收到组装好的上下文后，
判断 Bot 该做什么——回复、加表情、搜索，还是保持沉默。

决策流程（decide_action 内部按优先级排列）
------------------------------------------
    1. 快速短路（cooldown / bot_focus_count）→ NO_REPLY
    2. 时效性内容判断（关键词匹配）          → SEARCH（如启用）
    3. 被 @ 了                               → REPLY（强制，confidence=1.0）
    4. LLM 判断（可用时）                    → REPLY / REACT / NO_REPLY / SEARCH
    5. Rule-based fallback（LLM 不可用时）   → 同上，基于消息特征规则

两种决策方式的取舍
------------------
LLM 判断：
    优势：理解语义，能识别语境、话题跳转、讽刺语气等
    劣势：有延迟（约 2–5 秒）、偶有解析失败

Rule-based fallback：
    优势：纯同步，几乎零延迟，结果可预期
    劣势：只看关键词和元数据，会误判

实际运行时两者结合：先尝试 LLM，失败时自动降级到 fallback，
保证 Bot 在 LLM 不可用时仍能正常参与对话。

search_enabled vs search_allowed
---------------------------------
    search_enabled  : BrainPlanner 实例级别的全局开关（Config.search_action_enabled）
    search_allowed  : 单次消息级别的权限标志，由 AgentRuntime._search_allowed() 计算，
                      综合考虑全局开关 + "仅 @ 时搜索" 配置

    decide_action 接收 search_allowed 后，优先以它为准：
        effective = search_allowed if search_allowed is not None else self.search_enabled
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
import logging
import json

from chat.context.context_builder import ConversationContext
from chat.prompts.builder import PromptBuilder
from services.llm_client import LLMClient

logger = logging.getLogger("brain_planner")


# ---------------------------------------------------------------------------
# 决策类型枚举
# ---------------------------------------------------------------------------

class ActionType(Enum):
    """Bot 可以采取的四种行动类型。

    REPLY    - 生成文字回复并发送到频道
    NO_REPLY - 本次保持沉默（最常见的决策，Bot 不应该每条消息都回）
    REACT    - 只添加一个 emoji reaction，不发文字（适合图片、表情包等）
    SEARCH   - 先搜索网络获取最新信息，再生成回复（适合时效性问题）
    """
    REPLY    = "reply"
    NO_REPLY = "no_reply"
    REACT    = "react"
    SEARCH   = "search"


# ---------------------------------------------------------------------------
# 决策结果 DTO
# ---------------------------------------------------------------------------

@dataclass
class PlannerDecision:
    """BrainPlanner 一次决策的结构化结果。

    字段说明
    --------
    action      - 决策类型（ActionType 枚举）。
    reasoning   - 人类可读的决策原因，写入 trace 便于 debug（不放入 prompt）。
    confidence  - 置信度 0.0–1.0：
                  1.0 = 确定性规则（被@/冷却中）
                  0.8 = LLM 成功解析
                  0.5 = LLM 解析失败，keyword fallback
                  0.3–0.9 = rule-based fallback，视规则优先级而定
    tool_query  - SEARCH 决策时的建议搜索词（planner 从消息内容提炼）；
                  其他决策时为空字符串。
    """
    action: ActionType
    reasoning: str
    confidence: float = 0.0
    tool_query: str = ""

    def should_reply(self) -> bool:
        """本次决策是否为 REPLY（发文字）。"""
        return self.action == ActionType.REPLY

    def should_react(self) -> bool:
        """本次决策是否为 REACT（只加表情 reaction，不发文字）。"""
        return self.action == ActionType.REACT

    def should_search(self) -> bool:
        """本次决策是否为 SEARCH（先搜索再回复）。"""
        return self.action == ActionType.SEARCH


# ---------------------------------------------------------------------------
# 核心 Planner
# ---------------------------------------------------------------------------

class BrainPlanner:
    """基于 LLM + 规则的行动决策器。

    实例化参数
    ----------
    model        : 用于决策的 LLM 模型名（默认 deepseek-chat，轻量快速）。
    bot_name     : Bot 的名字，用于 prompt 构建。
    llm_client   : LLM 客户端，None 时自动创建默认实例。
    search_enabled: 全局搜索功能开关，由 Config.search_action_enabled 控制。
                    注意：单次消息级别的搜索权限由 decide_action 的 search_allowed 参数控制。

    生命周期
    --------
    BrainPlanner 是无状态的（每次 decide_action 都是独立的），
    可以在多个 guild 的消息处理中复用同一个实例。
    """

    def __init__(
        self,
        model: str = "deepseek-chat",
        bot_name: str = "菇菇",
        llm_client: LLMClient | None = None,
        search_enabled: bool = False,
    ):
        self.model = model
        self.bot_name = bot_name
        self.llm_client = llm_client or LLMClient()   # 未提供时使用默认配置
        self.search_enabled = search_enabled           # 全局搜索功能开关
        self.api_key = self.llm_client.api_key
        self.base_url = self.llm_client.base_url

        if not self.api_key:
            logger.warning("DEEPSEEK_API_KEY not set, Brain Planner will use fallback logic")

        # PromptBuilder 封装所有与 prompt 构建相关的逻辑，BrainPlanner 不直接拼字符串
        self.prompt_builder = PromptBuilder(bot_name=bot_name)

    # ------------------------------------------------------------------
    # 主决策入口
    # ------------------------------------------------------------------

    async def decide_action(
        self,
        context: ConversationContext,
        is_mentioned: bool = False,
        fallback_enabled: bool = True,
        search_allowed: Optional[bool] = None,
    ) -> PlannerDecision:
        """决定 Bot 对当前消息应采取的行动。

        决策优先级（从高到低）：
            P1. 冷却中 → NO_REPLY（最高优先，直接返回）
            P2. bot_focus_count 过高 → NO_REPLY（近期话题太集中于 Bot 自身）
            P3. 内容含时效关键词且搜索已启用 → SEARCH
            P4. 被 @ 了 → REPLY（强制，绕过 LLM 省时间）
            P5. LLM 决策（异步，可能 2–5 秒）
            P6. Rule-based fallback（LLM 不可用或抛异常时）

        Args:
            context:         组装好的对话上下文，含最近消息列表和 bot_state。
            is_mentioned:    是否直接 @ 了 Bot（P4 短路的前提）。
            fallback_enabled: LLM 失败时是否允许降级到 rule-based fallback；
                              False 时直接抛异常（适合测试场景）。
            search_allowed:  由 AgentRuntime._search_allowed() 传入的单次消息搜索权限。
                             - None → 使用 self.search_enabled（向下兼容）
                             - True/False → 以此为准，覆盖实例级 search_enabled

        Returns:
            PlannerDecision，保证总有返回值（即使是 NO_REPLY）。
        """
        # 取最后一条消息的内容（@mention 前缀已在上游剥离）
        latest_content = context.recent_messages[-1].content if context.recent_messages else ""

        # 合并搜索权限：runtime 传来的 search_allowed 优先，否则使用实例级全局开关
        # 设计原则：runtime 知道"这条消息是否被允许搜索"，planner 只知道"搜索功能是否开启"
        effective_search_enabled = search_allowed if search_allowed is not None else self.search_enabled

        # --- P1：冷却检查 ---
        # cooldown_count 由 SessionManager 在 Bot 密集发言后自动设置，
        # 目的是避免 Bot 连续刷屏。冷却期间一律不回复。
        if context.bot_state.cooldown_count > 0:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning=f"冷却中 (还剩 {context.bot_state.cooldown_count} 次)",
                confidence=1.0
            )

        # --- P2：bot_focus 检查 ---
        # 如果最近 N 条消息里有很多是在讨论 Bot 自身（如提到 "菇菇"），
        # Bot 主动沉默一下，避免变成话题中心而让对话变成人机问答。
        if context.bot_state.bot_focus_count >= 3:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="最近讨论我太多了，先沉默",
                confidence=1.0
            )

        # --- P3：时效性内容检查（可能触发 SEARCH）---
        # _should_search 用关键词启发式判断是否是时效性问题（"今天有什么活动？"）
        # 这里短路掉 LLM，因为时效性问题 LLM 的训练数据本就是滞后的，
        # 直接搜比让 LLM 猜或拒答更有用。
        if effective_search_enabled and self._should_search(latest_content):
            return PlannerDecision(
                action=ActionType.SEARCH,
                reasoning="最新消息需要查询时效信息",
                confidence=0.8,
                tool_query=self._build_search_query(latest_content),
            )

        # --- P4：被 @ 强制回复 ---
        # 被直接 @ 时，用户在等待 Bot 的回应，没有理由沉默。
        # 放在 P3 之后是为了：@ 的时效问题也应先去 SEARCH，再回复。
        if is_mentioned:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="被 @ 了，必须回复",
                confidence=1.0,
            )

        # --- P5：LLM 语义决策 ---
        # 前面的规则都没短路时，交给 LLM 做语义理解。
        # 失败时根据 fallback_enabled 决定是降级还是抛异常。
        if self.api_key:
            try:
                return await self._llm_decide(context, search_enabled=effective_search_enabled)
            except Exception as e:
                logger.error(f"LLM decision failed: {e}")
                if fallback_enabled:
                    logger.info("Falling back to rule-based decision")
                    return self._fallback_decide(context, search_enabled=effective_search_enabled)
                raise  # fallback_enabled=False 时重新抛出，让调用方感知到 LLM 不可用

        # --- P6：无 LLM 时纯 fallback ---
        if fallback_enabled:
            return self._fallback_decide(context, search_enabled=effective_search_enabled)

        # 以上路径都未匹配（无 LLM 且不允许 fallback），最终保底返回 NO_REPLY
        return PlannerDecision(
            action=ActionType.NO_REPLY,
            reasoning="LLM 不可用且未启用 fallback",
            confidence=0.0
        )

    # ------------------------------------------------------------------
    # LLM 决策路径
    # ------------------------------------------------------------------

    async def _llm_decide(
        self,
        context: ConversationContext,
        *,
        search_enabled: Optional[bool] = None,
    ) -> PlannerDecision:
        """调用 LLM 做语义决策，返回 PlannerDecision。

        LLM 输入/输出格式
        -----------------
        输入：PromptBuilder 生成的 system prompt（角色设定 + 决策规则）
              + user prompt（对话上下文格式化文本）

        输出期望 JSON：
            {"action": "reply" | "react" | "no_reply" | "search",
             "reasoning": "...",
             "tool_query": "..."  // SEARCH 时提供}

        解析失败处理：
            - 找不到 JSON → ValueError → 降级到关键词检测
            - JSON 解析失败 → 降级到关键词检测
            - API 超时/异常 → 向上抛出（由 decide_action 捕获后 fallback）

        Args:
            context:        对话上下文。
            search_enabled: 本次是否允许 SEARCH 决策；None 时使用 self.search_enabled。

        Returns:
            PlannerDecision，LLM 返回 "search" 但 search_enabled=False 时自动降级为 REPLY。
        """
        # 构建 planner 专用的 system/user prompt（含角色设定、输出格式说明）
        system_prompt = self.prompt_builder.build_planner_system_prompt(
            include_rules=True,
            include_personality=True
        )
        user_prompt = self.prompt_builder.build_planner_user_prompt(context)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        try:
            content = await self.llm_client.chat(
                messages,
                model=self.model,
                max_tokens=150,     # 决策输出很短，150 token 绰绰有余
                temperature=0.3,    # 低温：决策应稳定，不需要创意
                timeout=15.0,       # 15s 超时，避免影响消息响应体验
            )

            # --- JSON 解析 ---
            try:
                # 从响应中提取 JSON 对象（LLM 有时会在 JSON 前后加解释文字）
                start = content.find('{')
                end = content.rfind('}') + 1
                if start >= 0 and end > start:
                    json_str = content[start:end]
                    decision_data = json.loads(json_str)

                    action_str = decision_data.get("action", "no_reply")
                    reasoning = decision_data.get("reasoning", "LLM 未提供理由")

                    # 合并 search_enabled 状态（这里接收的是已计算好的 effective 值）
                    effective_search_enabled = (
                        self.search_enabled if search_enabled is None else search_enabled
                    )

                    # 将 LLM 返回的 action 字符串映射为 ActionType
                    latest_content = context.recent_messages[-1].content if context.recent_messages else ""
                    if (
                        action_str == "search"
                        and effective_search_enabled
                        and self._should_search(latest_content)
                    ):
                        action = ActionType.SEARCH     # 搜索决策，且已启用搜索
                    elif action_str == "reply" or action_str == "search":
                        # LLM 说要搜索但搜索未启用时，降级为普通回复
                        action = ActionType.REPLY
                    elif action_str == "react":
                        action = ActionType.REACT
                    else:
                        action = ActionType.NO_REPLY   # "no_reply" 或未知值

                    logger.info(f"🧠 Planner decision: {action.value} - {reasoning}")

                    return PlannerDecision(
                        action=action,
                        reasoning=reasoning,
                        confidence=0.8,   # LLM 成功解析，置信度 0.8
                        tool_query=decision_data.get("tool_query", ""),
                    )
                else:
                    raise ValueError("No JSON found in response")

            except (json.JSONDecodeError, ValueError) as e:
                # JSON 解析失败：不抛异常，降级到关键词检测
                logger.warning(f"Failed to parse LLM response: {e}")
                logger.debug(f"Raw response: {content}")
                # 最简单的关键词检测：找到 "reply" 且没有 "no_reply"
                if "reply" in content.lower() and "no_reply" not in content.lower():
                    return PlannerDecision(
                        action=ActionType.REPLY,
                        reasoning="LLM 建议回复（解析失败）",
                        confidence=0.5
                    )
                else:
                    return PlannerDecision(
                        action=ActionType.NO_REPLY,
                        reasoning="LLM 建议不回复（解析失败）",
                        confidence=0.5
                    )

        except Exception as e:
            # API 调用失败（网络超时、认证失败等），向上抛出让 decide_action 处理
            logger.error(f"LLM API call failed: {e}")
            raise

    # ------------------------------------------------------------------
    # Rule-based fallback 决策
    # ------------------------------------------------------------------

    def _fallback_decide(
        self,
        context: ConversationContext,
        *,
        search_enabled: Optional[bool] = None,
    ) -> PlannerDecision:
        """纯规则的备用决策逻辑，LLM 不可用时使用。

        规则优先级（从高到低，第一个匹配就返回）：
            1. 消息列表为空              → NO_REPLY
            2. cooldown 中              → NO_REPLY（与 decide_action P1 冗余，防御性）
            3. bot_focus 过高           → NO_REPLY（同上）
            4. 极短消息（<5字）含简单反应词  → NO_REPLY（避免对 "哈哈" 回复显得尬）
            5. 纯图片/表情包（无实质文字）   → REACT（加表情，不发文字）
            6. 含时效关键词              → SEARCH（如已启用）
            7. 触发关键词（"菇菇"/"舞萌"等）→ REPLY
            8. 含问号的中等长度消息       → REPLY
            9. 回复了 Bot 的消息         → REPLY
            10. 图片 + 有实质文字         → REPLY
            11. 链接 + 有实质文字         → REPLY
            12. 消息超过 20 字           → REPLY
            默认                         → NO_REPLY

        Args:
            context:        对话上下文。
            search_enabled: 本次是否允许 SEARCH 决策。

        Returns:
            PlannerDecision，同步返回，无外部依赖。
        """
        # 接收已计算好的 effective_search_enabled（None 时回退到实例级开关）
        effective_search_enabled = self.search_enabled if search_enabled is None else search_enabled

        # --- 规则 1：空消息列表 ---
        if not context.recent_messages:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="没有消息",
                confidence=1.0
            )

        # --- 规则 2：冷却中（防御性重复检查）---
        if context.bot_state.cooldown_count > 0:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning=f"冷却中 (还剩 {context.bot_state.cooldown_count} 次)",
                confidence=1.0,
            )

        # --- 规则 3：Bot 最近被讨论太多 ---
        if context.bot_state.bot_focus_count >= 3:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="最近讨论我太多了，先沉默",
                confidence=1.0,
            )

        last_message = context.recent_messages[-1]
        content_length = len(last_message.content.strip())

        # --- 规则 4：极短消息 + 简单反应词 → NO_REPLY ---
        # 避免对 "哈哈" "ok" "👍" 等没有实质内容的消息作出正式回复
        if content_length > 0 and content_length < 5:
            simple_reactions = ['哈哈', '呵呵', '好', '对', '行', '草', '星', 'ok', 'OK', '👍', '👎', '😂']
            if any(reaction in last_message.content for reaction in simple_reactions):
                return PlannerDecision(
                    action=ActionType.NO_REPLY,
                    reasoning="最新消息只是简单反应",
                    confidence=0.8
                )

        # --- 规则 5：纯图片/表情包（文字 <10 字）→ REACT ---
        # 图片配文字少 → 用户大概只是分享图，加表情比发文字更自然
        if last_message.has_image and content_length < 10:
            return PlannerDecision(
                action=ActionType.REACT,
                reasoning="只有图片/表情包，没有实质内容",
                confidence=0.7
            )

        # --- 规则 6：时效性内容 → SEARCH（如已启用）---
        if effective_search_enabled and self._should_search(last_message.content):
            return PlannerDecision(
                action=ActionType.SEARCH,
                reasoning="最新消息需要查询时效信息",
                confidence=0.75,
                tool_query=self._build_search_query(last_message.content),
            )

        # --- 规则 7：触发关键词 → REPLY ---
        # 提到 "菇菇"/"舞萌" 等关键词，大概率是在讨论 Bot 相关话题
        trigger_keywords = ['菇菇', '蘑菇', '舞萌', '吗', '怎么', '什么']
        if any(kw in last_message.content for kw in trigger_keywords):
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning=f"检测到触发关键词",
                confidence=0.7
            )

        # --- 规则 8：含问号的中等长度消息 → REPLY ---
        # 用户在提问，应该回答
        if content_length >= 5 and ('?' in last_message.content or '？' in last_message.content):
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="最新消息是在提问",
                confidence=0.6
            )

        # --- 规则 9：回复了 Bot 的消息 → REPLY ---
        # 用户专门 reply 了 Bot 的消息，表明想继续对话
        if last_message.is_reply_to_bot:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有人回复了我",
                confidence=0.9
            )

        # --- 规则 10：图片 + 有实质文字 → REPLY ---
        if last_message.has_image and content_length >= 10:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有图片且附有内容",
                confidence=0.5
            )

        # --- 规则 11：链接 + 有实质文字 → REPLY ---
        if last_message.has_link and content_length >= 10:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有链接且附有内容",
                confidence=0.4
            )

        # --- 规则 12：消息有足够长度 → REPLY ---
        # 超过 20 字的消息一般有实质内容，值得回应
        if content_length > 20:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="消息有实质内容",
                confidence=0.3
            )

        # --- 默认：保持沉默 ---
        return PlannerDecision(
            action=ActionType.NO_REPLY,
            reasoning="最新消息内容太少，不需回复",
            confidence=0.7
        )

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------

    def explain_decision(self, decision: PlannerDecision) -> str:
        """将决策结果格式化为人类可读的解释字符串（用于 debug 日志）。

        输出示例：
            💬 REPLY
            理由: 被 @ 了，必须回复
            置信度: [████████░░] 80.0%

        Args:
            decision: 待解释的决策结果。

        Returns:
            多行字符串，包含 emoji 图标、决策类型、原因和置信度进度条。
        """
        action_emoji_map = {
            ActionType.REPLY:    "💬",
            ActionType.REACT:    "😊",
            ActionType.NO_REPLY: "🤐",
            ActionType.SEARCH:   "🔎",
        }
        action_emoji = action_emoji_map.get(decision.action, "❓")
        # 10 格进度条：▓ 表示有，░ 表示无
        confidence_bar = "▓" * int(decision.confidence * 10) + "░" * (10 - int(decision.confidence * 10))

        return (
            f"{action_emoji} {decision.action.value.upper()}\n"
            f"理由: {decision.reasoning}\n"
            f"置信度: [{confidence_bar}] {decision.confidence:.1%}"
        )

    @staticmethod
    def _should_search(content: str) -> bool:
        """启发式判断消息是否是需要搜索的时效性问题。

        搜索只用于外部事实，不用于个人体验、图片评价和玩笑语境。
        因此不能只看 "今天 + 吗/么"；例如 "我今天吃了这个，你觉得怎么样"
        虽然包含 "今天" 和 "怎么样"，但它要的是群友式评价，不是联网搜索。

        Args:
            content: 消息正文（应已剥离 @ 前缀）。

        Returns:
            True 表示应该搜索；False 表示不需要。
        """
        content = content.strip()
        if not content:
            return False

        first_person_markers = ("我", "咱", "俺")
        personal_action_markers = ("吃", "喝", "做", "买", "拍", "发了", "发的")
        if any(me in content for me in first_person_markers) and any(
            action in content for action in personal_action_markers
        ):
            return False

        food_or_joke_markers = ("吃了啥", "吃了什么", "刚吃", "刚喝", "好吃吗")
        if any(marker in content for marker in food_or_joke_markers):
            return False

        external_search_terms = (
            "活动", "公告", "更新", "版本", "新闻", "价格",
            "开服", "维护", "限时", "联动", "卡池", "上线",
            "发布", "赛程", "日程", "截止", "天气",
        )
        schedule_terms = ("什么时候", "几点", "哪天", "日期", "时间", "开始", "结束")
        fresh_terms = ("今天", "现在", "最新", "目前", "最近", "刚刚")
        question_markers = (
            "吗", "？", "?", "多少", "有没有", "是否", "哪",
            "什么时间", "什么时候", "几点",
        )

        has_external_topic = any(term in content for term in external_search_terms)
        has_schedule_topic = any(term in content for term in schedule_terms)
        has_fresh_context = any(term in content for term in fresh_terms)
        is_question = any(marker in content for marker in question_markers)

        subjective_markers = ("你觉得", "怎么样", "好不好看", "像不像", "可爱吗", "帅吗")
        if any(marker in content for marker in subjective_markers) and not has_external_topic:
            return False

        group_arrangement_markers = (
            "我们", "咱们", "大家", "一起", "约", "挑个时间", "找个时间",
            "定个时间", "改天", "晚上", "今晚", "明天", "待会", "有空", "空吗",
        )
        if (
            has_schedule_topic
            and not has_external_topic
            and any(marker in content for marker in group_arrangement_markers)
        ):
            return False

        if has_schedule_topic and not has_external_topic and not is_question:
            return False

        return (has_external_topic or has_schedule_topic) and (
            has_fresh_context or is_question or has_schedule_topic
        )

    @staticmethod
    def _build_search_query(content: str) -> str:
        """从消息内容提炼搜索词。

        处理步骤：
            1. 去除首尾空白
            2. 删除 "@菇菇" 和 "菇菇"（Bot 名字对搜索无意义）
            3. 截断到 80 字（避免过长的搜索词）

        Args:
            content: 消息正文（可能含 @ 前缀残余）。

        Returns:
            清理后的搜索词字符串。
        """
        cleaned = content.strip()
        cleaned = cleaned.replace("@菇菇", "").replace("菇菇", "").strip()
        return cleaned[:80]   # 搜索词不宜过长，截断到 80 字
