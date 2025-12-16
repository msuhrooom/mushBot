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
    
    @commands.command(name="help")
    async def help_command(self, ctx: commands.Context) -> None:
        """Show all available commands."""
        help_text = """
**🍄 Mush Bot Commands**

**🎵 Music Commands**
`!play <URL or search>` - Play a YouTube song or playlist
`!queue` or `!q` - Show current queue
`!skip` - Skip current song
`!jump <index>` - Jump to song at index in queue
`!remove <index>` - Remove song at index from queue
`!loop` - Toggle loop mode for current song
`!stop` - Stop and clear queue
`!join` - Join your voice channel
`!leave` - Leave voice channel

**🎤 Voice Chat Commands**
`!vc_ready` - Start listening (or auto-starts when bot joins)
`!vc_stop` - Stop listening
Say "mush" (EN) or "菇菇" (ZH) to trigger voice recognition

**🤖 AI Commands (DeepSeek)**
`!ai <prompt>` - Chat with AI

**📚 Knowledge Base Commands**
`!kb_help` - Show knowledge base commands help
`!kb_search_game <query>` - Search game knowledge
`!kb_search_slang <query>` - Search internet slang
`!kb_stats` - View knowledge base statistics

**🌍 Other Commands**
`!hello` - Greet the bot
`!about` - About this bot
`!help` - Show this message
        """
        await ctx.send(help_text)

    @commands.command(name="voicetest", aliases=["vtest"])
    async def voice_test(self, ctx: commands.Context) -> None:
        """Minimal voice connect test (no recording/playback)."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("Join a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc = ctx.voice_client

        if vc and vc.channel.id != channel.id:
            await vc.move_to(channel)
        elif not vc:
            try:
                vc = await channel.connect()
            except Exception as exc:  # noqa: BLE001
                await ctx.send(f"Voice connect failed: {type(exc).__name__}: {exc}")
                return

        if not vc or not vc.is_connected():
            await ctx.send("Voice connect failed: not connected.")
            return

        endpoint = getattr(vc, "endpoint", None)
        sid = getattr(vc, "session_id", None)
        await ctx.send(
            f"Voice connected to {channel.name}. "
            f"Endpoint: {endpoint or 'unknown'}; session: {sid or 'n/a'}; "
            f"latency: {vc.latency*1000:.1f} ms"
        )
