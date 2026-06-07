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
        self.loop_mode: dict[int, bool] = {}  # guild_id -> is_looping

    @commands.command(name="ping")
    async def ping(self, ctx: commands.Context) -> None:
        await ctx.send("pong")

    @commands.command(name="play")
    async def play(self, ctx: commands.Context, *, query: str) -> None:
        """Queue a YouTube track or playlist and start playback if idle."""
        vc = await self.ensure_voice(ctx)
        if not vc:
            return

        guild_id = ctx.guild.id if ctx.guild else 0
        
        # Check if it's a playlist URL
        is_playlist = "list=" in query or "/playlist" in query
        
        if is_playlist:
            async with ctx.typing():
                await ctx.send("🎶 Loading playlist...")
                tracks = await self.youtube.resolve_playlist(query)
            
            if not tracks:
                await ctx.send("Could not load playlist or playlist is empty.")
                return
            
            # Queue all tracks
            for track in tracks:
                self.player.enqueue(guild_id, track)
            
            await ctx.send(f"✅ Added {len(tracks)} songs to queue")
        else:
            # Single video
            async with ctx.typing():
                track = await self.youtube.resolve(query)
            
            if not track:
                await ctx.send("Could not find audio for that query.")
                return
            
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
        self.loop_mode.pop(guild_id, None)
        vc = ctx.voice_client
        if vc and vc.is_connected():
            if vc.is_playing():
                vc.stop()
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
    
    @commands.command(name="loop")
    async def loop(self, ctx: commands.Context) -> None:
        """Toggle loop mode for the current song."""
        guild_id = ctx.guild.id if ctx.guild else 0
        current_mode = self.loop_mode.get(guild_id, False)
        self.loop_mode[guild_id] = not current_mode
        
        if self.loop_mode[guild_id]:
            await ctx.send("🔁 Loop enabled")
        else:
            await ctx.send("➡️ Loop disabled")
    
    @commands.command(name="queue", aliases=["q"])
    async def queue(self, ctx: commands.Context) -> None:
        """Show the current queue."""
        guild_id = ctx.guild.id if ctx.guild else 0
        queue = self.player.queues.get(guild_id)
        
        if not queue:
            await ctx.send("Queue is empty.")
            return
        
        # Show now playing
        now_playing = self.now_playing.get(guild_id)
        msg = "**🎵 Music Queue**\n\n"
        
        if now_playing:
            msg += f"**Now Playing:** {now_playing.title}\n\n"
        
        # Show upcoming tracks
        if queue:
            msg += "**Up Next:**\n"
            for i, track in enumerate(list(queue)[:10], 1):  # Show max 10 songs
                msg += f"{i}. {track.title}\n"
            
            if len(queue) > 10:
                msg += f"\n...and {len(queue) - 10} more songs"
        else:
            msg += "No songs in queue"
        
        await ctx.send(msg)
    
    @commands.command(name="jump")
    async def jump(self, ctx: commands.Context, index: int) -> None:
        """Jump to a specific song in the queue."""
        guild_id = ctx.guild.id if ctx.guild else 0
        queue = self.player.queues.get(guild_id)
        
        if not queue:
            await ctx.send("Queue is empty.")
            return
        
        if index < 1 or index > len(queue):
            await ctx.send(f"Invalid index. Queue has {len(queue)} songs.")
            return
        
        is_looping = self.loop_mode.get(guild_id, False)
        
        if is_looping:
            # In loop mode: rotate queue to bring target song to front
            # This preserves all songs
            queue.rotate(-(index - 1))
        else:
            # Not in loop mode: remove all songs before the target index
            for _ in range(index - 1):
                queue.popleft()
        
        # Skip current song to play the target
        vc = ctx.voice_client
        if vc and vc.is_playing():
            vc.stop()
            await ctx.send(f"⏩ Jumping to song #{index}")
        else:
            await ctx.send(f"Jumped to song #{index}")
    
    @commands.command(name="remove", aliases=["delete", "rm"])
    async def remove(self, ctx: commands.Context, index: int) -> None:
        """Remove a specific song from the queue."""
        guild_id = ctx.guild.id if ctx.guild else 0
        queue = self.player.queues.get(guild_id)
        
        if not queue:
            await ctx.send("Queue is empty.")
            return
        
        if index < 1 or index > len(queue):
            await ctx.send(f"Invalid index. Queue has {len(queue)} songs.")
            return
        
        # Convert deque to list, remove item, convert back
        queue_list = list(queue)
        removed_track = queue_list.pop(index - 1)
        
        # Clear and rebuild queue
        queue.clear()
        for track in queue_list:
            queue.append(track)
        
        await ctx.send(f"❌ Removed: {removed_track.title}")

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
        
        # In loop mode, we need to get the track without removing it
        is_looping = self.loop_mode.get(guild_id, False)
        
        if is_looping:
            queue = self.player.queues.get(guild_id)
            if not queue:
                self.now_playing.pop(guild_id, None)
                await ctx.send("Queue is empty.")
                return
            # Peek at first track without removing it
            track = queue[0]
            # Rotate queue to move played song to back
            queue.rotate(-1)
        else:
            track = self.player.next_track(guild_id)
            if not track:
                self.now_playing.pop(guild_id, None)
                await ctx.send("Queue is empty.")
                return

        self.now_playing[guild_id] = track
        
        # Fetch fresh stream URL to avoid 403 errors from expired URLs
        stream_url = await self.youtube.get_stream_url(track.webpage_url)
        if not stream_url:
            await ctx.send(f"⚠️ Failed to get stream URL for: {track.title}")
            # Try next track
            await self.start_next(ctx, vc)
            return

        def after_playback(error: Exception | None) -> None:
            coro = self._after_track(ctx, vc, error)
            asyncio.run_coroutine_threadsafe(coro, self.bot.loop)

        source = discord.FFmpegPCMAudio(
            stream_url,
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
            # In loop mode, queue rotation is handled in start_next
            # No need to re-queue here
            await self.start_next(ctx, vc)
