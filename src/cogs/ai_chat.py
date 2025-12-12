"""AI chat commands (stubbed)."""

from discord.ext import commands

from config import Config
from services.ai_engine import AIEngine
from services.session_manager import SessionManager


class AIChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.engine = AIEngine()
        self.sessions = SessionManager(cfg.data_dir)

    @commands.command(name="ai")
    async def ask(self, ctx: commands.Context, *, prompt: str) -> None:
        """Reply with a simple AI-generated response."""
        session = self.sessions.get_session(ctx.author.id)
        reply = self.engine.generate_reply(prompt, session=session)
        self.sessions.save_session(ctx.author.id, session)
        await ctx.send(reply)
