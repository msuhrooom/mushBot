"""Single-agent runtime for normal chat participation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import logging
from typing import Optional

from chat.brain.planner import ActionType, BrainPlanner, PlannerDecision
from chat.context.context_builder import BotState, ContextBuilder, ConversationContext
from chat.mood.mood_manager import MoodManager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator, ReplyStyle
from services.ai_engine import AIEngine
from services.memory_recall import MemoryRecallService
from services.search_tool import SearchToolService
from services.session_manager import SessionManager
from services.knowledge_v2 import KnowledgeService

logger = logging.getLogger("agent_runtime")


class AgentOutcomeKind(str, Enum):
    REPLY = "reply"
    REACT = "react"
    NO_REPLY = "no_reply"
    FAILED = "failed"


@dataclass
class AgentInput:
    guild_id: int
    channel_id: int
    user_id: int
    bot_user_id: int
    content: str
    guild_name: Optional[str] = None
    channel_name: Optional[str] = None
    is_mentioned: bool = False
    has_image: bool = False
    has_link: bool = False
    message_length: int = 0


@dataclass
class AgentDecision:
    action: ActionType
    reasoning: str
    confidence: float = 0.0
    tool_query: str = ""

    @classmethod
    def from_planner(cls, decision: PlannerDecision) -> "AgentDecision":
        return cls(
            action=decision.action,
            reasoning=decision.reasoning,
            confidence=decision.confidence,
            tool_query=decision.tool_query,
        )


@dataclass
class AgentContext:
    conversation: ConversationContext
    memory_snippets: list[str] = field(default_factory=list)
    knowledge_snippets: list[str] = field(default_factory=list)
    active_memory_recall: bool = True
    knowledge_retrieval_enabled: bool = True


@dataclass
class AgentOutcome:
    kind: AgentOutcomeKind
    reply_text: str = ""
    reaction: str = ""
    should_send: bool = False
    failure_reason: str = ""
    decision: Optional[AgentDecision] = None

    @classmethod
    def no_reply(cls, decision: Optional[AgentDecision] = None) -> "AgentOutcome":
        return cls(kind=AgentOutcomeKind.NO_REPLY, decision=decision)


class AgentContextAssembler:
    """Builds planner/reply context and injects retrieval snippets."""

    def __init__(
        self,
        context_builder: ContextBuilder,
        *,
        memory_recall_service: Optional[MemoryRecallService] = None,
        knowledge_service: Optional[KnowledgeService] = None,
        active_memory_recall: bool = True,
        memory_recall_limit: int = 3,
    ) -> None:
        self.context_builder = context_builder
        self.memory_recall_service = memory_recall_service
        self.knowledge_service = knowledge_service
        self.active_memory_recall = active_memory_recall
        self.memory_recall_limit = memory_recall_limit

    async def build(
        self,
        agent_input: AgentInput,
        recent_messages: list[tuple],
        bot_state: BotState,
    ) -> AgentContext:
        conversation = self.context_builder.build_from_message_data(
            message_data=recent_messages[-10:],
            bot_state=bot_state,
            bot_user_id=agent_input.bot_user_id,
            guild_name=agent_input.guild_name,
            channel_name=agent_input.channel_name,
        )

        memory_snippets: list[str] = []
        if self.active_memory_recall and self.memory_recall_service:
            memory_snippets = await self.memory_recall_service.retrieve(
                query=agent_input.content,
                user_id=agent_input.user_id,
                guild_id=agent_input.guild_id,
                channel_id=agent_input.channel_id,
                limit=self.memory_recall_limit,
            )
            conversation.memory_snippets = memory_snippets

        knowledge_snippets: list[str] = []
        if self.knowledge_service:
            try:
                snippets = await self.knowledge_service.retrieve(
                    agent_input.content,
                    agent_input.guild_id,
                    limit=3,
                )
                knowledge_snippets = [snippet.format_for_prompt() for snippet in snippets]
                conversation.knowledge_snippets = knowledge_snippets
            except Exception as exc:
                logger.warning("Knowledge retrieval failed: %s", exc)

        return AgentContext(
            conversation=conversation,
            memory_snippets=memory_snippets,
            knowledge_snippets=knowledge_snippets,
            active_memory_recall=self.active_memory_recall,
            knowledge_retrieval_enabled=self.knowledge_service is not None,
        )


class AgentRuntime:
    """Coordinates context assembly, planning, action execution, and outcome creation."""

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
        post_process_reply=None,
    ) -> None:
        self.context_assembler = context_assembler
        self.planner = planner
        self.ai_engine = ai_engine
        self.session_manager = session_manager
        self.reply_generator = reply_generator
        self.reaction_selector = reaction_selector
        self.mood_manager = mood_manager
        self.search_tool_service = search_tool_service
        self.post_process_reply = post_process_reply or (lambda text: text)

    async def handle_message(
        self,
        agent_input: AgentInput,
        *,
        recent_messages: list[tuple],
        bot_state: BotState,
    ) -> AgentOutcome:
        try:
            agent_context = await self.context_assembler.build(
                agent_input,
                recent_messages,
                bot_state,
            )
            planner_decision = await self.planner.decide_action(
                context=agent_context.conversation,
                is_mentioned=agent_input.is_mentioned,
                fallback_enabled=True,
            )
            decision = AgentDecision.from_planner(planner_decision)

            if planner_decision.should_search():
                return await self._handle_search(agent_input, agent_context, decision)
            if planner_decision.should_reply():
                return await self._handle_reply(agent_input, agent_context, decision)
            if planner_decision.should_react():
                return self._handle_react(agent_input, decision)

            return AgentOutcome.no_reply(decision)
        except Exception as exc:
            logger.exception("Agent runtime failed")
            return AgentOutcome(
                kind=AgentOutcomeKind.FAILED,
                failure_reason=str(exc),
            )

    async def _handle_reply(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        decision: AgentDecision,
    ) -> AgentOutcome:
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
            should_send=bool(reply),
            decision=decision,
        )

    async def _handle_search(
        self,
        agent_input: AgentInput,
        agent_context: AgentContext,
        decision: AgentDecision,
    ) -> AgentOutcome:
        if not self.search_tool_service:
            return await self._handle_reply(agent_input, agent_context, decision)

        result = await self.search_tool_service.search_for_reply(
            decision.tool_query or agent_input.content,
            agent_input.guild_id,
        )
        if not result.ok:
            return AgentOutcome(
                kind=AgentOutcomeKind.REPLY,
                reply_text="我刚查了下，没找到靠谱来源（",
                should_send=True,
                decision=decision,
            )

        agent_context.conversation.knowledge_snippets = [
            *(agent_context.conversation.knowledge_snippets or []),
            result.format_for_prompt(),
        ]
        reply = await self._generate_reply(
            agent_input,
            agent_context.conversation,
            ReplyStyle.ENGAGED,
        )
        return AgentOutcome(
            kind=AgentOutcomeKind.REPLY,
            reply_text=reply,
            should_send=bool(reply),
            decision=decision,
        )

    def _handle_react(self, agent_input: AgentInput, decision: AgentDecision) -> AgentOutcome:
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
            should_send=True,
            decision=decision,
        )

    async def _generate_reply(
        self,
        agent_input: AgentInput,
        conversation: ConversationContext,
        style: ReplyStyle,
    ) -> str:
        mood_state = self.mood_manager.get_mood_state(agent_input.guild_id)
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
