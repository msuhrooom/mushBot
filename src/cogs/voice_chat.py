"""Voice chat listener that records and responds to triggers."""

import os
import asyncio
import discord
from discord.ext import commands
from discord.sinks import WaveSink
from pydub import AudioSegment, silence
import speech_recognition as sr
from pydub import AudioSegment

from services.language_manager import lang_manager
from services.wake_word import detect_wake_word

RECORD_SECONDS = 1.5

class VoiceChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg=None):
        self.bot = bot
        self.cfg = cfg
        self.connections: dict[int, discord.VoiceClient] = {}
        self.auto_listen_guilds: set[int] = set()  # Guilds with auto-listen enabled
        self.ai_cog = None  # Will be set after bot starts

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        """Auto-start listening when bot joins a voice channel."""
        # Check if the bot joined a voice channel
        if member.id != self.bot.user.id:
            return
        
        # Bot joined a channel
        if after.channel and not before.channel:
            guild_id = after.channel.guild.id
            vc = member.guild.voice_client
            
            if vc and vc.is_connected() and not vc.recording:
                # Find a text channel to send messages to
                text_channel = None
                for channel in member.guild.text_channels:
                    if channel.permissions_for(member.guild.me).send_messages:
                        text_channel = channel
                        break
                
                if text_channel:
                    await self._start_listening(vc, text_channel)
                    await text_channel.send("🍄 菇菇开始听啦！Say 'mush …' (EN) or '菇菇 …' (中文)")
    
    async def _start_listening(self, vc, channel):
        """Start the listening loop."""
        if not vc or not vc.is_connected():
            return
        
        if vc.recording:
            return
        
        self.connections[channel.guild.id] = vc
        
        vc.start_recording(
            WaveSink(),
            self.on_voice_done,
            channel,
        )
        
        # Auto-stop so callback fires
        async def auto_stop():
            await asyncio.sleep(RECORD_SECONDS)
            if vc.is_connected() and vc.recording:
                vc.stop_recording()
        
        self.bot.loop.create_task(auto_stop())
    
    @commands.command(name="vc_ready")
    async def vc_ready(self, ctx: commands.Context) -> None:
        """Start listening for 'mush …' or '菇菇 …'."""
        if not ctx.author.voice:
            await ctx.send("Join a voice channel first.")
            return

        channel = ctx.author.voice.channel
        vc: discord.VoiceClient | None = ctx.voice_client

        # Connect or move
        if vc and vc.is_connected():
            if vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            try:
                vc = await channel.connect()
            except Exception as exc:
                await ctx.send(f"Voice connection failed: {exc}")
                return

        if not vc or not vc.is_connected():
            await ctx.send("Voice connection failed.")
            return

        # 🔴 PY-CORD FIX: use vc.recording (bool), NOT is_recording()
        if vc.recording:
            await ctx.send("Already listening.")
            return

        await self._start_listening(vc, ctx.channel)
        await ctx.send("🍄 菇菇开始听啦！Say 'mush …' (EN) or '菇菇 …' (中文)")

    @commands.command(name="vc_stop")
    async def vc_stop(self, ctx: commands.Context) -> None:
        """Stop listening."""
        vc = self.connections.pop(ctx.guild.id, None)

        if vc and vc.is_connected() and vc.recording:
            vc.stop_recording()
            await ctx.send("Stopped listening.")
        else:
            await ctx.send("Not currently listening.")

    async def on_voice_done(self, sink, channel):
        """Process wake word detection and continue listening."""
        guild_id = channel.guild.id
        vc = self.connections.get(guild_id)
        
        print(f"[VC] on_voice_done: {len(sink.audio_data)} users")
        
        wake_word_detected = False
        for user_id, audio in sink.audio_data.items():
            audio_bytes = audio.file.getvalue()
            print(f"[VC] User {user_id}: {len(audio_bytes)} bytes")
            
            if len(audio_bytes) == 0:
                print(f"[VC] Skipping empty audio for user {user_id}")
                continue
            
            # Convert raw audio data to proper WAV
            # Discord outputs: 48kHz, 2 channels (stereo), 16-bit PCM
            from pydub import AudioSegment
            import io
            
            # Create AudioSegment from raw PCM data
            audio_segment = AudioSegment(
                data=audio_bytes,
                sample_width=2,  # 16-bit = 2 bytes
                frame_rate=48000,  # Discord's sample rate
                channels=2  # Stereo
            )
            
            print(f"[VC] Audio segment: {len(audio_segment)}ms")
            
            # Export to proper WAV file
            wav = f"wake_{user_id}.wav"
            audio_segment.export(wav, format="wav")
            print(f"[VC] Exported to {wav}")

            lang = detect_wake_word(wav)
            if os.path.exists(wav):
                os.remove(wav)

            if lang:
                wake_word_detected = True
                # 🟢 Wake-word feedback (ONLY here)
                if lang == "zh":
                    await channel.send("🍄 菇菇听到啦，你有什么事呀～")
                else:
                    await channel.send("🍄 Mush heard you, what's up?")

                # Now record the long sentence
                await self._record_full_sentence(user_id, lang, channel, vc)
                break
        
        # Continue listening if connected and not processing full sentence
        if vc and vc.is_connected() and not wake_word_detected:
            await self._restart_listening(vc, channel)

    
    async def _record_full_sentence(self, user_id, lang, channel, vc):
        """Record a longer audio segment after wake word is detected."""
        if not vc or not vc.is_connected():
            return
        
        # Record for 10 seconds to capture the full sentence
        vc.start_recording(
            WaveSink(),
            self.on_full_sentence,
            channel,
            user_id,
            lang,
        )
        
        # Auto-stop after 10 seconds
        async def auto_stop():
            await asyncio.sleep(6)
            if vc.is_connected() and vc.recording:
                vc.stop_recording()
        
        self.bot.loop.create_task(auto_stop())
    
    async def on_full_sentence(self, sink, channel, user_id, lang):
        """Process the full sentence after wake word."""
        guild_id = channel.guild.id
        vc = self.connections.get(guild_id)
        recognizer = sr.Recognizer()

        audio = sink.audio_data.get(user_id)
        if not audio:
            print(f"[VC] No audio data for user {user_id}")
            # Restart listening loop
            if vc and vc.is_connected():
                await self._restart_listening(vc, channel)
            return
        
        # Convert raw audio data to proper WAV (same as wake word detection)
        
        audio_bytes = audio.file.getvalue()
        print(f"[VC] Full sentence - User {user_id}: {len(audio_bytes)} bytes")
        
        if len(audio_bytes) == 0:
            print(f"[VC] Skipping empty full sentence audio")
            if vc and vc.is_connected():
                await self._restart_listening(vc, channel)
            return
        
        # Create AudioSegment from raw PCM data
        audio_segment = AudioSegment(
            data=audio_bytes,
            sample_width=2,  # 16-bit = 2 bytes
            frame_rate=48000,  # Discord's sample rate
            channels=2  # Stereo
        )
        
        print(f"[VC] Full sentence audio: {len(audio_segment)}ms")
        
        # Export to proper WAV file
        wav = f"full_{user_id}.wav"
        audio_segment.export(wav, format="wav")
        print(f"[VC] Exported full sentence to {wav}")

        try:
            with sr.AudioFile(wav) as source:
                audio_data = recognizer.record(source)

            # Use language detected from wake word
            language_code = "zh-CN" if lang == "zh" else "en-US"
            text = recognizer.recognize_google(audio_data, language=language_code)
            
            # Send what was heard
            await channel.send(f"🍄 菇菇听到<@{user_id}>说：{text}")
            
            # Generate AI response using AI chat cog (with session memory)
            try:
                # Get AI chat cog if not already cached
                if not self.ai_cog:
                    self.ai_cog = self.bot.get_cog('AIChatCog')
                
                if self.ai_cog:
                    session = self.ai_cog.sessions.get_session(user_id)
                    ai_reply = await self.ai_cog.engine.generate_reply(text, session=session)
                    self.ai_cog.sessions.save_session(user_id, session)
                    await channel.send(f"🍄 {ai_reply}")
                else:
                    await channel.send("🥺 AI cog not loaded...")
            except Exception as ai_error:
                import traceback
                print(f"[VC] AI error: {ai_error}")
                print(traceback.format_exc())
                await channel.send("🥺 菇菇脑子短路了...")
        except sr.UnknownValueError:
            await channel.send("🥺 菇菇没听清，再说一次好不好～")
        except Exception as e:
            await channel.send(f"Error: {e}")
        finally:
            if os.path.exists(wav):
                os.remove(wav)
            
            # Restart listening loop
            if vc and vc.is_connected():
                await self._restart_listening(vc, channel)
    
    async def _restart_listening(self, vc, channel):
        """Restart the continuous listening loop."""
        if not vc or not vc.is_connected():
            return
        
        vc.start_recording(
            WaveSink(),
            self.on_voice_done,
            channel,
        )
        
        # Auto-stop so callback fires
        async def auto_stop():
            await asyncio.sleep(RECORD_SECONDS)
            if vc.is_connected() and vc.recording:
                vc.stop_recording()
        
        self.bot.loop.create_task(auto_stop())
