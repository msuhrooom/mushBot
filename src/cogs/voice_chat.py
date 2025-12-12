# cogs/voicechat.py
import discord
from discord.ext import commands
from discord.sinks import WaveSink
from pydub import AudioSegment, silence
import speech_recognition as sr
import os
from services.ai_engine import ai
from services.language_manager import lang_manager

class VoiceChatCog(commands.Cog):
    def __init__(self, bot, cfg=None):
        self.bot = bot
        self.cfg = cfg
        self.connections = {}

    @commands.command(name="vc_ready")
    async def vc_ready(self, ctx):
        if not ctx.author.voice:
            return await ctx.send("Join a voice channel first.")
        channel = ctx.author.voice.channel

        # Try to connect – let Pycord retry on its own
        try:
            await channel.connect()
        except discord.ClientException as exc:
            # Don’t immediately declare failure; check after the coroutine returns
            pass
        except Exception as exc:
            return await ctx.send(f"Voice connection failed: {exc}")

        vc = ctx.voice_client
        if not vc or vc.channel.id != channel.id:
            # Now it’s safe to say the connection failed
            return await ctx.send(
                "Voice connection failed: no supported encryption modes from gateway. "
                "Ensure FFmpeg, Opus and PyNaCl are installed and try again."
            )

        # Start recording only after confirming connection
        self.connections[ctx.guild.id] = vc
        vc.start_recording(WaveSink(), self.on_voice_done, ctx.channel)
        await ctx.send("Listening! Say 'mush…' for English or '菇菇…' for Chinese.")
    
    @commands.command(name="vc_stop")
    async def vc_stop(self, ctx):
        vc = ctx.guild.voice_client

        if not vc:
            await ctx.send("Not in a voice channel.")
            return

        try:
            if getattr(vc, "recording", False):
                vc.stop_recording()
        except Exception:
            pass

        try:
            await vc.disconnect(force=True)
        except Exception:
            pass

        await ctx.send("Stopped listening and left.")

    @commands.command(name="join")
    async def join(self, ctx):
        """Join the caller's voice channel."""
        if not ctx.author.voice:
            return await ctx.send("You need to be in a voice channel first.")
        channel = ctx.author.voice.channel
        await channel.connect()

        vc = ctx.voice_client
        if not vc:
            await ctx.send("Failed to connect to voice.")
            return

# Otherwise: SUCCESS

        vc = ctx.voice_client
        if not vc or vc.channel.id != channel.id:
            return await ctx.send(
                "Voice connection failed: no supported encryption modes. "
                "Check FFmpeg, Opus and PyNaCl."
            )
        await ctx.send(f"Joined {channel.name}.")

    @commands.command(name="leave")
    async def leave(self, ctx):
        vc = ctx.guild.voice_client  # source of truth

        if vc is None:
            await ctx.send("I'm not in a voice channel.")
            return

        # Stop recording if active (discord.py style)
        try:
            if getattr(vc, "recording", False):
                vc.stop_recording()
        except Exception:
            pass  # recording state may already be half-torn-down

        # Always force disconnect
        try:
            await vc.disconnect(force=True)
        except Exception:
            pass

        await ctx.send("Left the voice channel.")

    @commands.command(name="vc_stop")
    async def vc_stop(self, ctx):
        """Stop listening."""
        vc = self.connections.pop(ctx.guild.id, None)
        if vc:
            # Stop the recording if it's running
            try:
                vc.stop_recording()
            except Exception:
                pass
            # Disconnect after stopping recording
            try:
                await vc.disconnect()
            except Exception:
                pass
            await ctx.send("Stopped listening and left the voice channel.")

    async def on_voice_done(self, sink: discord.sinks.WaveSink,
                        channel: discord.TextChannel, *args):
        recognizer = sr.Recognizer()
        for user_id, audio in sink.audio_data.items():
            filename = f"{user_id}.wav"
            with open(filename, "wb") as f:
                f.write(audio.file.getvalue())

            # Split on silence (≥1s) to get the first sentence
            seg = AudioSegment.from_wav(filename)
            chunks = silence.split_on_silence(
                seg,
                min_silence_len=1000,
                silence_thresh=seg.dBFS - 14,
                keep_silence=100
            )
            if not chunks:
                os.remove(filename)
                continue
            first_chunk = chunks[0]
            chunk_file = f"chunk_{user_id}.wav"
            first_chunk.export(chunk_file, format="wav")
            os.remove(filename)

            # Recognize the speech; default to English for trigger detection
            with sr.AudioFile(chunk_file) as source:
                audio_data = recognizer.record(source)
            try:
                transcript = recognizer.recognize_google(audio_data, language="en-US")
            except sr.UnknownValueError:
                os.remove(chunk_file)
                continue
            os.remove(chunk_file)

            # Echo what was heard before handling triggers
            await channel.send(f"菇菇听到有人说：“{transcript}”")

            lower = transcript.lower().strip()
            if lower.startswith(("mush", "菇菇", "gugu")):
                trigger, *rest = lower.split(maxsplit=1)
                query = rest[0] if rest else ""
                lang = "zh" if trigger in ("菇菇", "gugu") else "en"
                # Update preferred language (optional)
                lang_manager.set(user_id, lang)
                # Re-recognize in Chinese if needed
                if lang == "zh":
                    try:
                        transcript = recognizer.recognize_google(audio_data,
                                                                language="zh-CN")
                        query = transcript[len(trigger):].strip()
                    except sr.UnknownValueError:
                        pass
                reply = ai.reply(user_id, query)
                await channel.send(f"<@{user_id}>: {reply}")
