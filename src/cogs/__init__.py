"""Cog registration helpers."""

from typing import Iterable
from discord.ext import commands

from config import Config
from .ai_chat import AIChatCog
from .language import LanguageCog
from .misc import MiscCog
from .music import MusicCog
from .voice_chat import VoiceChatCog
from .knowledge_admin import KnowledgeAdminCog

async def register_cogs(bot: commands.Bot, cfg: Config) -> None:
    """Register all cogs with the bot."""
    for cog in _build_cogs(bot, cfg):
        result = bot.add_cog(cog)
        if hasattr(result, "__await__"):
            await result


def _build_cogs(bot: commands.Bot, cfg: Config) -> Iterable[commands.Cog]:
    return (
        MusicCog(bot, cfg),
        LanguageCog(bot, cfg),
        AIChatCog(bot, cfg),
        MiscCog(bot, cfg),
        VoiceChatCog(bot, cfg),
        KnowledgeAdminCog(bot, cfg),
    )
