"""Music-related commands (stubbed)."""

import logging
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

    @commands.command(name="join", aliases=["summon"])
    async def join(self, ctx: commands.Context) -> None:
        """Join (or move to) the caller's voice channel."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("You need to be in a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc = ctx.voice_client

        if vc and vc.channel.id != channel.id:
            await vc.move_to(channel)
        elif not vc:
            try:
                vc = await channel.connect()
            except Exception as exc:  # noqa: BLE001
                logging.exception("Voice connection failed during join")
                await ctx.send(f"Voice connection failed: {type(exc).__name__}: {exc}")
                return

        if not vc or not vc.is_connected():
            await ctx.send("Voice connection failed: not connected.")
            return

        await ctx.send(f"Joined {channel.name}.")

    @commands.command(name="leave", aliases=["dc", "disconnect"])
    async def leave(self, ctx: commands.Context) -> None:
        """Disconnect from voice if connected."""
        if ctx.voice_client:
            await ctx.voice_client.disconnect()
            await ctx.send("Left the voice channel.")
        else:
            await ctx.send("I'm not connected to a voice channel.")
