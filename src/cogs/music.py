"""Music commands with YouTube playback."""

import asyncio
import logging
import discord
from discord.ext import commands

from config import Config
from services.player import Player, Track
from services.youtube import YouTubeClient


FFMPEG_BEFORE_OPTS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTS = "-vn"


class MusicCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.cfg = cfg
        self.player = Player()
        self.youtube = YouTubeClient()
        self.now_playing: dict[int, Track] = {}

    @commands.command(name="ping")
    async def ping(self, ctx: commands.Context) -> None:
        await ctx.send("pong")

    @commands.command(name="play")
    async def play(self, ctx: commands.Context, *, query: str) -> None:
        """Queue a YouTube track and start playback if idle."""
        vc = await self.ensure_voice(ctx)
        if not vc:
            return

        async with ctx.typing():
            track = await self.youtube.resolve(query)
        if not track:
            await ctx.send("Could not find audio for that query.")
            return

        guild_id = ctx.guild.id if ctx.guild else 0
        self.player.enqueue(guild_id, track)
        await ctx.send(f"Queued: {track.title}")

        if not vc.is_playing() and not vc.is_paused():
            await self.start_next(ctx, vc)

    @commands.command(name="skip")
    async def skip(self, ctx: commands.Context) -> None:
        """Skip the current track."""
        vc = ctx.voice_client
        if not vc or not vc.is_connected():
            await ctx.send("Not connected to voice.")
            return
        if vc.is_playing():
            vc.stop()
            await ctx.send("Skipped.")
        else:
            await ctx.send("Nothing is playing.")

    @commands.command(name="stop")
    async def stop(self, ctx: commands.Context) -> None:
        """Stop playback and clear the queue."""
        guild_id = ctx.guild.id if ctx.guild else 0
        self.player.queues.pop(guild_id, None)
        vc = ctx.voice_client
        if vc and vc.is_connected():
            if vc.is_playing():
                vc.stop()
            await vc.disconnect()
        await ctx.send("Stopped and cleared the queue.")

    @commands.command(name="join", aliases=["summon"])
    async def join(self, ctx: commands.Context) -> None:
        """Join (or move to) the caller's voice channel with minimal checks."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("You need to be in a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc = ctx.voice_client

        if vc and vc.channel.id != channel.id:
            await vc.move_to(channel)
        elif not vc:
            try:
                await channel.connect()
            except Exception as exc:  # noqa: BLE001
                logging.exception("Voice connection failed during join")
                await ctx.send(f"Voice connection failed: {type(exc).__name__}: {exc}")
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

    async def ensure_voice(self, ctx: commands.Context) -> discord.VoiceClient | None:
        """Ensure the bot is connected to the author's voice channel."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("You need to be in a voice channel first.")
            return None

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
                return None

        if not vc or not vc.is_connected():
            await ctx.send("Voice connection failed: not connected.")
            return None
        return vc

    async def start_next(
        self, ctx: commands.Context, vc: discord.VoiceClient
    ) -> None:
        """Start the next track in the queue for this guild."""
        guild_id = ctx.guild.id if ctx.guild else 0
        track = self.player.next_track(guild_id)
        if not track:
            self.now_playing.pop(guild_id, None)
            await ctx.send("Queue is empty.")
            return

        self.now_playing[guild_id] = track

        def after_playback(error: Exception | None) -> None:
            coro = self._after_track(ctx, vc, error)
            asyncio.run_coroutine_threadsafe(coro, self.bot.loop)

        source = discord.FFmpegPCMAudio(
            track.stream_url,
            before_options=FFMPEG_BEFORE_OPTS,
            options=FFMPEG_OPTS,
        )
        vc.play(source, after=after_playback)
        await ctx.send(f"Now playing: {track.title}")

    async def _after_track(
        self, ctx: commands.Context, vc: discord.VoiceClient, error: Exception | None
    ) -> None:
        if error:
            logging.exception("Error during playback", exc_info=error)
            await ctx.send(f"Playback error: {error}")
        if vc.is_connected():
            await self.start_next(ctx, vc)
