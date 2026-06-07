"""Brain Planner - Decides WHEN and HOW the bot should respond."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
import logging
import json

from chat.context.context_builder import ConversationContext
from chat.prompts.builder import PromptBuilder
from services.llm_client import LLMClient

logger = logging.getLogger("brain_planner")


class ActionType(Enum):
    """Types of actions the bot can take."""
    REPLY = "reply"           # Generate a response
    NO_REPLY = "no_reply"     # Stay silent
    REACT = "react"           # Just add a reaction emoji
    SEARCH = "search"         # Search the web before replying


@dataclass
class PlannerDecision:
    """Decision made by the brain planner."""
    action: ActionType
    reasoning: str
    confidence: float = 0.0  # 0.0 to 1.0
    tool_query: str = ""
    
    def should_reply(self) -> bool:
        """Check if the decision is to reply."""
        return self.action == ActionType.REPLY
    
    def should_react(self) -> bool:
        """Check if the decision is to react with emoji."""
        return self.action == ActionType.REACT

    def should_search(self) -> bool:
        """Check if the decision is to search before replying."""
        return self.action == ActionType.SEARCH


class BrainPlanner:
    """Brain Planner uses LLM to decide when and how to respond.
    
    This component thinks before acting, analyzing:
    - Conversation flow
    - Bot's current state
    - Recent interaction patterns
    - Message content and context
    """
    
    def __init__(
        self,
        model: str = "deepseek-chat",
        bot_name: str = "菇菇",
        llm_client: LLMClient | None = None,
        search_enabled: bool = False,
    ):
        """Initialize the brain planner.
        
        Args:
            model: LLM model to use for planning decisions
            bot_name: Name of the bot
        """
        self.model = model
        self.bot_name = bot_name
        self.llm_client = llm_client or LLMClient()
        self.search_enabled = search_enabled
        self.api_key = self.llm_client.api_key
        self.base_url = self.llm_client.base_url
        
        if not self.api_key:
            logger.warning("DEEPSEEK_API_KEY not set, Brain Planner will use fallback logic")
        
        # Use PromptBuilder for modular prompts
        self.prompt_builder = PromptBuilder(bot_name=bot_name)
    
    async def decide_action(
        self, 
        context: ConversationContext,
        is_mentioned: bool = False,
        fallback_enabled: bool = True
    ) -> PlannerDecision:
        """Decide what action to take based on conversation context.
        
        Args:
            context: The conversation context
            is_mentioned: Whether the bot was @mentioned
            fallback_enabled: Use rule-based fallback if LLM unavailable
            
        Returns:
            PlannerDecision with action and reasoning
        """
        latest_content = context.recent_messages[-1].content if context.recent_messages else ""

        # Quick decision: Don't reply if in cooldown or too focused
        if context.bot_state.cooldown_count > 0:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning=f"冷却中 (还剩 {context.bot_state.cooldown_count} 次)",
                confidence=1.0
            )

        if context.bot_state.bot_focus_count >= 3:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="最近讨论我太多了，先沉默",
                confidence=1.0
            )

        # Quick decision: Search timely questions if enabled, including mentions.
        if self.search_enabled and self._should_search(latest_content):
            return PlannerDecision(
                action=ActionType.SEARCH,
                reasoning="最新消息需要查询时效信息",
                confidence=0.8,
                tool_query=self._build_search_query(latest_content),
            )

        # Quick decision: Always reply if mentioned
        if is_mentioned:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="被 @ 了，必须回复",
                confidence=1.0,
            )
        
        # Use LLM for nuanced decisions
        if self.api_key:
            try:
                return await self._llm_decide(context)
            except Exception as e:
                logger.error(f"LLM decision failed: {e}")
                if fallback_enabled:
                    logger.info("Falling back to rule-based decision")
                    return self._fallback_decide(context)
                raise
        
        # No LLM available, use fallback
        if fallback_enabled:
            return self._fallback_decide(context)
        
        return PlannerDecision(
            action=ActionType.NO_REPLY,
            reasoning="LLM 不可用且未启用 fallback",
            confidence=0.0
        )
    
    async def _llm_decide(self, context: ConversationContext) -> PlannerDecision:
        """Use LLM to make a decision.
        
        Args:
            context: Conversation context
            
        Returns:
            PlannerDecision from LLM
        """
        # Build prompts using PromptBuilder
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
                max_tokens=150,
                temperature=0.3,
                timeout=15.0,
            )
            
            # Extract JSON from response
            try:
                # Try to find JSON in the response
                start = content.find('{')
                end = content.rfind('}') + 1
                if start >= 0 and end > start:
                    json_str = content[start:end]
                    decision_data = json.loads(json_str)
                    
                    action_str = decision_data.get("action", "no_reply")
                    reasoning = decision_data.get("reasoning", "LLM 未提供理由")
                    
                    # Map action string to ActionType
                    if action_str == "search" and self.search_enabled:
                        action = ActionType.SEARCH
                    elif action_str == "reply" or action_str == "search":
                        action = ActionType.REPLY
                    elif action_str == "react":
                        action = ActionType.REACT
                    else:
                        action = ActionType.NO_REPLY
                    
                    logger.info(f"🧠 Planner decision: {action.value} - {reasoning}")
                    
                    return PlannerDecision(
                        action=action,
                        reasoning=reasoning,
                        confidence=0.8,
                        tool_query=decision_data.get("tool_query", ""),
                    )
                else:
                    raise ValueError("No JSON found in response")
                    
            except (json.JSONDecodeError, ValueError) as e:
                logger.warning(f"Failed to parse LLM response: {e}")
                logger.debug(f"Raw response: {content}")
                # Fallback: check for keywords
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
            logger.error(f"LLM API call failed: {e}")
            raise
    
    def _fallback_decide(self, context: ConversationContext) -> PlannerDecision:
        """Rule-based fallback decision logic.
        
        This is used when LLM is unavailable. Uses simple heuristics.
        Prioritizes latest message content over conversation context.
        
        Args:
            context: Conversation context
            
        Returns:
            PlannerDecision based on rules
        """
        if not context.recent_messages:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="没有消息",
                confidence=1.0
            )

        if context.bot_state.cooldown_count > 0:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning=f"冷却中 (还剩 {context.bot_state.cooldown_count} 次)",
                confidence=1.0,
            )

        if context.bot_state.bot_focus_count >= 3:
            return PlannerDecision(
                action=ActionType.NO_REPLY,
                reasoning="最近讨论我太多了，先沉默",
                confidence=1.0,
            )
        
        last_message = context.recent_messages[-1]
        content_length = len(last_message.content.strip())
        
        # Priority 1: Check message substance
        # Very short messages (< 5 chars) are likely just reactions
        if content_length > 0 and content_length < 5:
            # Check if it's just emojis or very short reactions
            simple_reactions = ['哈哈', '呵呵', '好', '对', '行', '草', '星', 'ok', 'OK', '👍', '👎', '😂']
            if any(reaction in last_message.content for reaction in simple_reactions):
                return PlannerDecision(
                    action=ActionType.NO_REPLY,
                    reasoning="最新消息只是简单反应",
                    confidence=0.8
                )
        
        # Priority 2: Check if only image/sticker without substantial text
        if last_message.has_image and content_length < 10:
            # Image with very little or no text - should react, not reply
            return PlannerDecision(
                action=ActionType.REACT,
                reasoning="只有图片/表情包，没有实质内容",
                confidence=0.7
            )

        # Priority 2.5: Fresh/time-sensitive questions should search first.
        if self.search_enabled and self._should_search(last_message.content):
            return PlannerDecision(
                action=ActionType.SEARCH,
                reasoning="最新消息需要查询时效信息",
                confidence=0.75,
                tool_query=self._build_search_query(last_message.content),
            )
        
        # Priority 3: Check for trigger keywords (high priority)
        trigger_keywords = ['菇菇', '蘑菇', '舞萌', '吗', '怎么', '什么']
        if any(kw in last_message.content for kw in trigger_keywords):
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning=f"检测到触发关键词",
                confidence=0.7
            )

        # Priority 3.5: Reply to clear question-like messages.
        if content_length >= 5 and ('?' in last_message.content or '？' in last_message.content):
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="最新消息是在提问",
                confidence=0.6
            )
        
        # Priority 4: Check if it's a reply to bot
        if last_message.is_reply_to_bot:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有人回复了我",
                confidence=0.9
            )
        
        # Priority 5: Check for substantial content with image
        if last_message.has_image and content_length >= 10:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有图片且附有内容",
                confidence=0.5
            )
        
        # Priority 6: Check for links with context
        if last_message.has_link and content_length >= 10:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="有链接且附有内容",
                confidence=0.4
            )
        
        # Priority 7: Message length check (requires substantial content)
        if content_length > 20:
            return PlannerDecision(
                action=ActionType.REPLY,
                reasoning="消息有实质内容",
                confidence=0.3
            )
        
        # Default: don't reply (no substantial content in latest message)
        return PlannerDecision(
            action=ActionType.NO_REPLY,
            reasoning="最新消息内容太少，不需回复",
            confidence=0.7
        )
    
    def explain_decision(self, decision: PlannerDecision) -> str:
        """Get a human-readable explanation of the decision.
        
        Args:
            decision: The planner decision
            
        Returns:
            Explanation string
        """
        action_emoji_map = {
            ActionType.REPLY: "💬",
            ActionType.REACT: "😊",
            ActionType.NO_REPLY: "🤐",
            ActionType.SEARCH: "🔎",
        }
        action_emoji = action_emoji_map.get(decision.action, "❓")
        confidence_bar = "▓" * int(decision.confidence * 10) + "░" * (10 - int(decision.confidence * 10))
        
        return (
            f"{action_emoji} {decision.action.value.upper()}\n"
            f"理由: {decision.reasoning}\n"
            f"置信度: [{confidence_bar}] {decision.confidence:.1%}"
        )

    @staticmethod
    def _should_search(content: str) -> bool:
        if not content.strip():
            return False
        temporal_keywords = (
            "今天",
            "现在",
            "最新",
            "活动",
            "更新",
            "版本",
            "新闻",
            "价格",
            "开服",
            "维护",
            "限时",
            "公告",
            "什么时候",
            "几点",
        )
        question_markers = ("吗", "么", "？", "?")
        return any(word in content for word in temporal_keywords) and (
            any(marker in content for marker in question_markers)
            or any(word in content for word in ("活动", "公告", "更新", "维护", "新闻"))
        )

    @staticmethod
    def _build_search_query(content: str) -> str:
        cleaned = content.strip()
        cleaned = cleaned.replace("@菇菇", "").replace("菇菇", "").strip()
        return cleaned[:80]
