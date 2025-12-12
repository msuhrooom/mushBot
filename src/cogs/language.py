"""Language selection commands."""

from discord.ext import commands

from config import Config
from services.language_manager import LanguageManager
from translations import translate


class LanguageCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.manager = LanguageManager(cfg.data_dir)
        self.default_lang = cfg.default_lang

    @commands.command(name="lang")
    async def set_language(self, ctx: commands.Context, lang: str | None = None) -> None:
        """Set or display the user's language."""
        user_id = ctx.author.id
        if lang:
            self.manager.set_language(user_id, lang)
            await ctx.send(translate(lang, "lang_set"))
        else:
            current = self.manager.get_language(user_id) or self.default_lang
            await ctx.send(f"Current language: {current}")
