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

    @commands.command(name="join", aliases=["summon"])
    async def join(self, ctx: commands.Context) -> None:
        """Join the caller's voice channel or move if already connected."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("You need to be in a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc = ctx.voice_client

        if vc:
            if vc.channel.id == channel.id:
                await ctx.send(f"I'm already in {channel.name}.")
                return
            await vc.move_to(channel)
            await ctx.send(f"Moved to {channel.name}.")
            return

        try:
            await channel.connect()
            await ctx.send(f"Joined {channel.name}.")
        except IndexError:
            await ctx.send(
                "Voice connection failed (no encryption modes from gateway). "
                "Check voice dependencies (ffmpeg/opus/PyNaCl) and network, then retry."
            )
        except Exception as exc:  # noqa: BLE001 - surface connect failures
            await ctx.send(f"Voice connection failed: {exc}")

    @commands.command(name="join", aliases=["summon"])
    async def join(self, ctx: commands.Context) -> None:
        # Ensure the user is in voice
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("You need to be in a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc = ctx.voice_client

        if vc:
            if vc.channel.id == channel.id:
                await ctx.send(f"I'm already in {channel.name}.")
            else:
                await vc.move_to(channel)
                await ctx.send(f"Moved to {channel.name}.")
        else:
            try:
                await channel.connect()
                await ctx.send(f"Joined {channel.name}.")
            except IndexError:
                await ctx.send(
                    "Voice connection failed (no encryption modes from gateway). "
                    "Check voice deps (ffmpeg/opus/PyNaCl) and network, then retry."
                )
            except Exception as exc:  # noqa: BLE001
                await ctx.send(f"Voice connection failed: {exc}")

    @commands.command(name="leave", aliases=["dc", "disconnect"])
    async def leave(self, ctx: commands.Context) -> None:
        if ctx.voice_client:
            await ctx.voice_client.disconnect()
            await ctx.send("Left the voice channel.")
        else:
            await ctx.send("I'm not connected to a voice channel.")
