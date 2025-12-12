"""Miscellaneous utility commands."""

from discord.ext import commands

from translations import translate


class MiscCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg) -> None:
        self.bot = bot
        self.default_lang = cfg.default_lang

    @commands.command(name="hello")
    async def hello(self, ctx: commands.Context) -> None:
        lang = getattr(ctx.author, "lang", None) or self.default_lang
        await ctx.send(translate(lang, "greet", user=ctx.author.display_name))

    @commands.command(name="about")
    async def about(self, ctx: commands.Context) -> None:
        await ctx.send("Simple Discord bot scaffold with music, language, and AI placeholders.")
