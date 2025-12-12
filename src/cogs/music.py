"""Music-related commands (stubbed)."""

from discord.ext import commands

from config import Config
from services.player import Player
from services.youtube import YouTubeClient


class MusicCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.cfg = cfg
        self.player = Player()
        self.youtube = YouTubeClient()

    @commands.command(name="ping")
    async def ping(self, ctx: commands.Context) -> None:
        await ctx.send("pong")

    @commands.command(name="play")
    async def play(self, ctx: commands.Context, *, query: str) -> None:
        """Queue a song; currently a stub."""
        track = self.youtube.search(query)
        self.player.enqueue(ctx.guild.id if ctx.guild else 0, track)
        await ctx.send(f"Queued: {track.title}")
