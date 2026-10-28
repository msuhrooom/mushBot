"""Cog registration helpers."""

from typing import Iterable
from discord.ext import commands

from config import Config
from services.app_services import AppServices
from .ai_chat import AIChatCog
from .language import LanguageCog
from .misc import MiscCog
from .music import MusicCog
from .voice_chat import VoiceChatCog
from .daily_news import DailyNewsCog
from .knowledge_admin import KnowledgeAdminCog
from .agent_debug import AgentDebugCog
from .chronicle import ChronicleCog
from .followup import FollowupCog
from .member_dossier import MemberDossierCog
from .heartbeat import HeartbeatCog
from .lore import LoreCog
from .maimai import MaimaiCog
from .ongeki import OngekiCog

async def register_cogs(bot: commands.Bot, cfg: Config, services: AppServices | None = None) -> None:
    """Register all cogs with the bot."""
    for cog in _build_cogs(bot, cfg, services):
        result = bot.add_cog(cog)
        if hasattr(result, "__await__"):
            await result


def _build_cogs(
    bot: commands.Bot,
    cfg: Config,
    services: AppServices | None = None,
) -> Iterable[commands.Cog]:
    return (
        MusicCog(bot, cfg),
        LanguageCog(bot, cfg),
        AIChatCog(bot, cfg, services=services),
        MiscCog(bot, cfg),
        VoiceChatCog(bot, cfg),
        KnowledgeAdminCog(bot, cfg, services=services),
        LoreCog(bot, cfg, services=services),
        AgentDebugCog(bot, cfg, services=services),
        *(
            [DailyNewsCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [ChronicleCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [FollowupCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [MemberDossierCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [HeartbeatCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [MaimaiCog(bot, cfg, services)]
            if services is not None
            else []
        ),
        *(
            [OngekiCog(bot, cfg, services)]
            if services is not None
            else []
        ),
    )
