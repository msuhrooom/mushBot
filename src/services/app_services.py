"""Application service container for mushBot."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Optional

from config import Config
from services.ai_engine import AIEngine
from services.llm_client import LLMClient
from services.chronicle_service import ChronicleRepository, ChronicleService
from services.followup_service import FollowupRepository, FollowupService
from services.member_dossier_service import (
    MemberDossierRepository,
    MemberDossierService,
)
from services.heartbeat_service import HeartbeatService
from services.lore_service import LoreService
from services.maimai_service import (
    LxnsClient,
    MaimaiBindingRepository,
    MaimaiService,
)
from services.ongeki_service import OngekiBindingRepository, OngekiService
from services.maimai_b50_image import B50Renderer
from services.maimai_b50_pack import B50PackRenderer
from services.memory_recall import MemoryRecallService
from services.memory_manager import get_memory_manager, MemoryManager
from services.mongodb_manager import MongoDBManager
from services.session_manager import SessionManager
from services.user_profiler import get_user_profiler, UserProfiler
from services.knowledge_v2 import (
    KnowledgeCandidateRepository,
    KnowledgeCandidateService,
    KnowledgeEntryRepository,
    KnowledgeRiskAssessor,
    KnowledgeService,
)
from services.repositories import (
    FeedbackRepository,
    GuildStatsRepository,
    MemoryRepository,
    MessageHistoryRepository,
    SessionRepository,
    UserPreferenceRepository,
)
from chat.agent import (
    AgentBrain,
    AgentContextAssembler,
    AgentRuntime,
    AgentTraceReader,
    AgentTraceRecorder,
    BrainRuntime,
    BrainShadowComparisonRecorder,
)
from chat.agent.live_sinks import LiveBrainSink
from chat.brain.planner import BrainPlanner
from chat.context.context_builder import ContextBuilder
from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from chat.mood.mood_manager import mood_manager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator
from services.image_describer import ImageDescriber
from services.search_tool import SearchToolService


@dataclass
class AppServices:
    """Shared dependencies used by cogs and background tasks."""

    config: Config
    mongo: MongoDBManager
    llm_client: LLMClient
    ai_engine: AIEngine
    session_manager: SessionManager
    memory_manager: MemoryManager
    memory_recall_service: MemoryRecallService
    user_profiler: UserProfiler
    brain_planner: BrainPlanner
    session_repository: SessionRepository
    message_history_repository: MessageHistoryRepository
    feedback_repository: FeedbackRepository
    guild_stats_repository: GuildStatsRepository
    user_preference_repository: UserPreferenceRepository
    memory_repository: MemoryRepository
    knowledge_entries: KnowledgeEntryRepository
    knowledge_candidates: KnowledgeCandidateRepository
    knowledge_risk_assessor: KnowledgeRiskAssessor
    knowledge_service: KnowledgeService
    knowledge_candidate_service: KnowledgeCandidateService
    lore_service: LoreService
    chronicle_service: ChronicleService
    followup_service: FollowupService
    member_dossier_service: MemberDossierService
    maimai_service: MaimaiService
    maimai_b50_renderer: B50Renderer
    maimai_b50_pack_renderer: Optional[B50PackRenderer]
    ongeki_service: OngekiService
    heartbeat_service: HeartbeatService
    image_describer: Optional[ImageDescriber]
    search_tool_service: SearchToolService
    agent_trace_reader: AgentTraceReader
    agent_trace_recorder: AgentTraceRecorder
    shadow_brain: Optional[AgentBrain]
    shadow_comparison_recorder: Optional[BrainShadowComparisonRecorder]
    agent_context_assembler: AgentContextAssembler
    agent_runtime: AgentRuntime
    brain_runtime: BrainRuntime

    @property
    def auto_candidate_learning_enabled(self) -> bool:
        return self.config.auto_candidate_learning

    async def setup_indexes(self) -> None:
        await self.knowledge_entries.setup_indexes()
        await self.knowledge_candidates.setup_indexes()
        await self.chronicle_service.repository.setup_indexes()
        await self.followup_service.repository.setup_indexes()
        await self.member_dossier_service.repository.setup_indexes()
        await self.maimai_service.repository.setup_indexes()
        await self.ongeki_service.repository.setup_indexes()


def build_app_services(cfg: Config, mongo: MongoDBManager) -> AppServices:
    """Build all shared services once during bot startup."""
    llm_client = LLMClient(default_model=cfg.deepseek_model)
    ai_engine = AIEngine(llm_client=llm_client)
    session_manager = SessionManager(cfg.data_dir)
    memory_manager = get_memory_manager(mongo)
    memory_recall_service = MemoryRecallService(memory_manager)
    user_profiler = get_user_profiler(mongo)
    brain_planner = BrainPlanner(
        llm_client=llm_client,
        search_enabled=cfg.search_action_enabled,
    )
    session_repository = SessionRepository(mongo)
    message_history_repository = MessageHistoryRepository(mongo)
    feedback_repository = FeedbackRepository(mongo)
    guild_stats_repository = GuildStatsRepository(mongo)
    user_preference_repository = UserPreferenceRepository(mongo)
    memory_repository = MemoryRepository(mongo)

    knowledge_entries = KnowledgeEntryRepository(mongo)
    knowledge_service = KnowledgeService(knowledge_entries)
    knowledge_candidates = KnowledgeCandidateRepository(mongo)
    knowledge_risk_assessor = KnowledgeRiskAssessor(
        trusted_domains=cfg.knowledge_trusted_domains,
        min_auto_approve_confidence=cfg.knowledge_min_auto_approve_confidence,
        auto_approve_low_risk=cfg.auto_approve_low_risk,
    )

    def searcher_factory(guild_id: Optional[int]) -> KnowledgeSearcher:
        return KnowledgeSearcher(
            llm_client=llm_client,
            mongo_manager=mongo,
            guild_id=guild_id,
        )

    knowledge_candidate_service = KnowledgeCandidateService(
        candidate_repository=knowledge_candidates,
        knowledge_service=knowledge_service,
        searcher_factory=searcher_factory,
        risk_assessor=knowledge_risk_assessor,
    )
    lore_service = LoreService(
        entry_repository=knowledge_entries,
        candidate_repository=knowledge_candidates,
        knowledge_service=knowledge_service,
        llm_client=llm_client,   # 用于可选的 LLM 批量验证（!lore_scan --llm）
    )
    chronicle_repository = ChronicleRepository(mongo)
    chronicle_service = ChronicleService(
        repository=chronicle_repository,
        llm_client=llm_client,
    )
    member_dossier_repository = MemberDossierRepository(mongo)
    member_dossier_service = MemberDossierService(
        repository=member_dossier_repository,
        llm_client=llm_client,
    )
    maimai_service = MaimaiService(
        client=LxnsClient(cfg.maimai_lxns_token),
        repository=MaimaiBindingRepository(mongo),
    )
    ongeki_service = OngekiService(
        api_base=cfg.ongeki_b110_api,
        repository=OngekiBindingRepository(mongo),
    )
    maimai_cache_dir = os.path.join(cfg.data_dir, "maimai")
    maimai_b50_renderer = B50Renderer(
        cache_dir=maimai_cache_dir,
        font_path=cfg.maimai_font_path,
    )
    # 有官方素材包就用贴图版（还原官方观感），否则保持 None、上层回退自绘版
    maimai_resource_dir = cfg.maimai_resource_dir or os.path.join(maimai_cache_dir, "resource")
    maimai_b50_pack_renderer: Optional[B50PackRenderer] = None
    if os.path.isdir(maimai_resource_dir):
        candidate = B50PackRenderer(
            resource_dir=maimai_resource_dir,
            cache_dir=maimai_cache_dir,
            theme=cfg.maimai_b50_theme,
        )
        if candidate.available:
            maimai_b50_pack_renderer = candidate
    followup_repository = FollowupRepository(mongo)
    followup_service = FollowupService(
        repository=followup_repository,
        local_utc_offset=cfg.followup_local_utc_offset,
        llm_client=llm_client,
        max_pending_per_user=cfg.followup_max_pending_per_user,
        min_gap_minutes=cfg.followup_min_gap_minutes,
        voice_rendering=cfg.followup_voice_rendering,
    )
    heartbeat_service = HeartbeatService(
        llm_client=llm_client,
        local_utc_offset=cfg.followup_local_utc_offset,
        lull_minutes=cfg.heartbeat_lull_minutes,
        active_within_hours=cfg.heartbeat_active_within_hours,
        self_quiet_hours=cfg.heartbeat_self_quiet_hours,
    )
    search_tool_service = SearchToolService(
        searcher_factory,
        cache_seconds=cfg.search_action_cache_seconds,
    )
    agent_context_assembler = AgentContextAssembler(
        ContextBuilder(bot_name="菇菇"),
        memory_recall_service=memory_recall_service,
        knowledge_service=knowledge_service,
        chronicle_service=chronicle_service,
        member_dossier_service=member_dossier_service,
        active_memory_recall=cfg.active_memory_recall,
        memory_recall_limit=cfg.memory_recall_limit,
    )
    agent_trace_path = os.path.join(cfg.data_dir, "agent_traces.jsonl")
    agent_trace_reader = AgentTraceReader(agent_trace_path)
    agent_trace_recorder = AgentTraceRecorder(agent_trace_path)
    shadow_brain = AgentBrain(llm_client, model=cfg.deepseek_model) if cfg.brain_shadow_enabled else None
    shadow_comparison_path = (
        cfg.brain_shadow_comparison_path
        or os.path.join(cfg.data_dir, "brain_shadow_comparisons.md")
    )
    shadow_comparison_recorder = (
        BrainShadowComparisonRecorder(shadow_comparison_path)
        if cfg.brain_shadow_enabled
        else None
    )
    # Phase 2：live tool-calling brain + 真实副作用 sink
    brain_sink = LiveBrainSink(
        followup_service=followup_service,
        memory_manager=memory_manager,
        followup_enabled=cfg.followup_enabled,
    )
    brain_runtime = BrainRuntime(
        llm_client,
        model=cfg.deepseek_model,
        sink=brain_sink,
        search_tool=search_tool_service if cfg.search_action_enabled else None,
    )
    agent_runtime = AgentRuntime(
        context_assembler=agent_context_assembler,
        planner=brain_planner,
        ai_engine=ai_engine,
        session_manager=session_manager,
        reply_generator=ReplyGenerator(bot_name="菇菇"),
        reaction_selector=ReactionSelector(),
        mood_manager=mood_manager,
        search_tool_service=search_tool_service,
        trace_recorder=agent_trace_recorder,
        shadow_brain=shadow_brain,
        shadow_comparison_recorder=shadow_comparison_recorder,
        brain_runtime=brain_runtime,
        brain_mode=cfg.brain_mode,
        search_action_enabled=cfg.search_action_enabled,
        search_action_only_mentioned=cfg.search_action_only_mentioned,
    )

    image_describer = (
        ImageDescriber(
            api_key=cfg.vision_api_key,
            model=cfg.vision_model,
            base_url=cfg.vision_base_url,
        )
        if cfg.vision_api_key
        else None
    )

    return AppServices(
        config=cfg,
        mongo=mongo,
        llm_client=llm_client,
        ai_engine=ai_engine,
        session_manager=session_manager,
        memory_manager=memory_manager,
        memory_recall_service=memory_recall_service,
        user_profiler=user_profiler,
        brain_planner=brain_planner,
        session_repository=session_repository,
        message_history_repository=message_history_repository,
        feedback_repository=feedback_repository,
        guild_stats_repository=guild_stats_repository,
        user_preference_repository=user_preference_repository,
        memory_repository=memory_repository,
        knowledge_entries=knowledge_entries,
        knowledge_candidates=knowledge_candidates,
        knowledge_risk_assessor=knowledge_risk_assessor,
        knowledge_service=knowledge_service,
        knowledge_candidate_service=knowledge_candidate_service,
        lore_service=lore_service,
        chronicle_service=chronicle_service,
        followup_service=followup_service,
        member_dossier_service=member_dossier_service,
        maimai_service=maimai_service,
        maimai_b50_renderer=maimai_b50_renderer,
        maimai_b50_pack_renderer=maimai_b50_pack_renderer,
        ongeki_service=ongeki_service,
        heartbeat_service=heartbeat_service,
        image_describer=image_describer,
        search_tool_service=search_tool_service,
        agent_trace_reader=agent_trace_reader,
        agent_trace_recorder=agent_trace_recorder,
        shadow_brain=shadow_brain,
        shadow_comparison_recorder=shadow_comparison_recorder,
        agent_context_assembler=agent_context_assembler,
        agent_runtime=agent_runtime,
        brain_runtime=brain_runtime,
    )
