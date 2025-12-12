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
        """Start listening for 'mush …' or '菇菇 …' in the voice channel."""
        if not ctx.author.voice:
            return await ctx.send("Join a voice channel first.")
        channel = ctx.author.voice.channel
        vc = ctx.voice_client
        if vc:
            if vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            try:
                vc = await channel.connect()
            except IndexError:
                await ctx.send(
                    "Voice connection failed (no encryption modes from gateway). "
                    "Check voice deps (ffmpeg/opus/PyNaCl) and network, then retry."
                )
                return
        self.connections[ctx.guild.id] = vc
        vc.start_recording(WaveSink(), self.on_voice_done, ctx.channel)
        await ctx.send("Listening! Say 'mush …' for English or '菇菇 …' for Chinese.")

    @commands.command(name="vc_stop")
    async def vc_stop(self, ctx):
        """Stop listening."""
        vc = self.connections.pop(ctx.guild.id, None)
        if vc:
            vc.stop_recording()
            await ctx.send("Stopped listening.")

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
