"""AI chat commands with interrupt functionality."""

import time
import random
import asyncio
import logging
import discord
from typing import List
from discord.ext import commands

from config import Config
from services.ai_engine import AIEngine
from services.session_manager import SessionManager
from services.mongodb_manager import get_mongodb_manager
from services.memory_manager import get_memory_manager, MemoryImportance
from services.user_profiler import get_user_profiler
from services.app_services import AppServices
from services.knowledge_v2 import KnowledgeService, KnowledgeCandidateService
from services.memory_recall import MemoryRecallService
from services.search_tool import SearchToolService
from chat.agent import AgentInput, AgentOutcome, AgentOutcomeKind, AgentRuntime
from chat.context.context_builder import ContextBuilder, BotState
from chat.brain.planner import BrainPlanner
from chat.mood.mood_manager import mood_manager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator, ReplyStyle


class AIChatCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices | None = None,
    ) -> None:
        self.bot = bot
        self.services = services
        self.engine = services.ai_engine if services else AIEngine()
        self.sessions = services.session_manager if services else SessionManager(cfg.data_dir)
        self.mongo = services.mongo if services else get_mongodb_manager()
        self.memory_manager = services.memory_manager if services else get_memory_manager(self.mongo)
        self.user_profiler = services.user_profiler if services else get_user_profiler(self.mongo)
        self.message_history_repository = (
            services.message_history_repository if services else None
        )
        self.knowledge_service: KnowledgeService | None = (
            services.knowledge_service if services else None
        )
        self.knowledge_candidate_service: KnowledgeCandidateService | None = (
            services.knowledge_candidate_service if services else None
        )
        self.memory_recall_service: MemoryRecallService | None = (
            services.memory_recall_service if services else None
        )
        self.search_tool_service: SearchToolService | None = (
            services.search_tool_service if services else None
        )
        self.agent_runtime: AgentRuntime | None = services.agent_runtime if services else None
        if self.agent_runtime:
            self.agent_runtime.post_process_reply = self._post_process_reply
        self.context_builder = ContextBuilder(bot_name="菇菇")
        self.brain_planner = services.brain_planner if services else BrainPlanner()
        self.reaction_selector = ReactionSelector()
        self.reply_generator = ReplyGenerator(bot_name="菇菇")
        self.image_describer = services.image_describer if services else None
        
        # 最近消息追踪 ((guild_id, channel_id) -> list of (timestamp, user_id, content, has_image, has_link, message))
        self.recent_messages: dict[tuple[int, int], list] = {}
        
        # @ 追踪 ((guild_id, channel_id) -> (user_id -> list of (timestamp, is_empty_content)))
        self.recent_mentions: dict[tuple[int, int], dict[int, list]] = {}
        
        # 玩梗控制状态 ((guild_id, channel_id) -> state)
        self.joke_state: dict[tuple[int, int], dict] = {}  # {recent_joke: bool, cooldown: int, bot_focus_count: int, last_reply_time: float}
        
        # 配置
        self.COOLDOWN = 20 
        self.RECENT_WINDOW_MINUTES = 5  # 最近消息窗口：5分钟
        self.MIN_MESSAGES_TO_CONSIDER = 2  # 最少需要2条人类消息
        self.BASE_INTERRUPT_CHANCE = 0.20  # 基础插话概率：20%
        self.EMPTY_MENTION_THRESHOLD = 3  # 连续纯@达到这个次数触发特殊反应
        self.tics = ["（", "！"]
        
        # 新增：回复冷却系统 (15秒) - 按 channel 维度
        self.REPLY_COOLDOWN_SECONDS = 15
        self.last_reply_times: dict[tuple[int, int], float] = {}  # (guild_id, channel_id) -> timestamp
        
        # 玩梗检测关键词
        self.JOKE_KEYWORDS = ['bug', '舞萌', '出勤', '菜']
        
        # 被夸/调戏检测关键词
        self.COMPLIMENT_KEYWORDS = ['太强了', '强', '厉害', '牛逼', '大神']

    @commands.command(name="ai")
    async def ask(self, ctx: commands.Context, *, prompt: str) -> None:
        """Reply with a simple AI-generated response."""
        session = await self.sessions.get_session_async(ctx.author.id)
        reply = await self.engine.generate_reply(prompt, session=session)
        await self.sessions.save_session_async(ctx.author.id, session)
        await ctx.send(reply)
    
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """监听所有消息 - 偶尔插话功能"""
        # 过滤条件
        if self._should_ignore(message):
            return
        
        guild_id = message.guild.id if message.guild else 0
        if guild_id == 0:
            return
        
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)  # Use (guild, channel) as key
        
        # 记录消息
        self._record_message(message)

        # 立刻描述图片并存入记录，让 planner 和后续对话都能看到图片内容
        if message.attachments and self.image_describer and self.image_describer.is_available:
            await self._enrich_record_with_image_desc(message, context_key)

        # 检查是否 @ bot
        if self.bot.user in message.mentions:
            await self._handle_mention(message)
            return
        
        # 初始化状态
        self._init_channel_state(context_key)
        
        # 更新 bot_focus_count
        self._update_bot_focus(context_key, message)
        
        # 判断是否考虑插话 (minimum message count check)
        if not self._is_eligible_to_interrupt(context_key):
            return
        
        recent = self.recent_messages.get(context_key, [])
        state = self.joke_state[context_key]  # Get state for this channel

        if not self.agent_runtime:
            await self._legacy_interrupt_decision(message, context_key, recent, state)
            return

        now = time.time()
        if now - self.last_reply_times.get(context_key, 0) < self.REPLY_COOLDOWN_SECONDS:
            return

        mood_state = mood_manager.get_mood_state(guild_id)
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )
        outcome = await self.agent_runtime.handle_message(
            self._agent_input_from_message(message, is_mentioned=False),
            recent_messages=recent,
            bot_state=bot_state,
        )
        await self._handle_agent_outcome(message, outcome, context_key)

    async def _legacy_interrupt_decision(self, message, context_key, recent, state) -> None:
        guild_id = message.guild.id
        mood_state = mood_manager.get_mood_state(guild_id)
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )
        conv_context = self.context_builder.build_from_message_data(
            message_data=recent[-10:],
            bot_state=bot_state,
            bot_user_id=self.bot.user.id,
            guild_name=message.guild.name if message.guild else None,
            channel_name=message.channel.name if hasattr(message.channel, 'name') else None
        )
        await self._enrich_context_for_message(message, conv_context)
        decision = await self.brain_planner.decide_action(
            context=conv_context,
            is_mentioned=False,
            fallback_enabled=True
        )
        if decision.should_search():
            await self._search_and_reply(message, decision.tool_query or message.content, conv_context)
        elif decision.should_reply():
            await self._interrupt(message, conv_context=conv_context)
        elif decision.should_react():
            await self._react_to_message(message)

    def _agent_input_from_message(self, message: discord.Message, *, is_mentioned: bool) -> AgentInput:
        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        return AgentInput(
            guild_id=message.guild.id,
            channel_id=message.channel.id,
            user_id=message.author.id,
            bot_user_id=self.bot.user.id,
            content=message.content,
            guild_name=message.guild.name if message.guild else None,
            channel_name=message.channel.name if hasattr(message.channel, 'name') else None,
            is_mentioned=is_mentioned,
            has_image=has_image,
            has_link=has_link,
            message_length=len(message.content),
        )

    async def _handle_agent_outcome(
        self,
        message: discord.Message,
        outcome: AgentOutcome,
        context_key: tuple[int, int],
    ) -> None:
        _log = logging.getLogger("ai_chat")
        if outcome.decision:
            _log.debug(
                "[AGENT] %s - %s (confidence: %.1%%)",
                outcome.decision.action.value,
                outcome.decision.reasoning,
                outcome.decision.confidence * 100,
            )

        if outcome.kind == AgentOutcomeKind.FAILED:
            _log.warning("[AGENT] failed: %s", outcome.failure_reason)
            return

        if outcome.kind == AgentOutcomeKind.NO_REPLY or not outcome.should_send:
            return

        guild_id = message.guild.id
        state = self.joke_state[context_key]
        if outcome.kind == AgentOutcomeKind.REACT and outcome.reaction:
            try:
                await message.add_reaction(outcome.reaction)
                mood_manager.apply_bot_reply_cost(guild_id, cost=1.0)
            except discord.errors.HTTPException as exc:
                _log.warning("[AGENT] cannot add reaction: %s", exc)
            return

        if outcome.kind == AgentOutcomeKind.REPLY and outcome.reply_text:
            if self._is_joke(outcome.reply_text):
                state['recent_joke'] = True
                state['cooldown'] = random.randint(2, 3)
            now = time.time()
            state['last_reply_time'] = now
            self.last_reply_times[context_key] = now
            mood_manager.apply_bot_reply_cost(guild_id)
            await message.channel.send(outcome.reply_text)
            return

    def _should_ignore(self, message: discord.Message) -> bool:
        """判断是否应该忽略这条消息"""
        # 忽略 bot 自己
        if message.author.id == self.bot.user.id:
            return True
        
        # 忽略所有 bot
        if message.author.bot:
            return True
        
        # 忽略 DM
        if not message.guild:
            return True
        
        # 忽略命令
        if message.content.startswith(('!', '/', '.')):
            return True
        
        # 忽略空消息
        if not message.content.strip() and not message.attachments:
            return True
        
        return False
    
    def _record_message(self, message: discord.Message):
        """记录消息到最近消息列表"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        
        if context_key not in self.recent_messages:
            self.recent_messages[context_key] = []
        
        # Analyze sentiment and update mood (still guild-wide)
        sentiment = mood_manager.analyze_message_sentiment(message.content)
        is_compliment = any(kw in message.content for kw in self.COMPLIMENT_KEYWORDS)
        is_mention = self.bot.user in message.mentions
        
        mood_manager.update_mood(
            guild_id=guild_id,
            sentiment=sentiment,
            is_compliment=is_compliment,
            is_mention=is_mention,
            message_length=len(message.content)
        )
        
        # 检测特征
        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        
        channel_name = message.channel.name if hasattr(message.channel, 'name') else str(channel_id)
        content_preview = message.content[:50] + '...' if len(message.content) > 50 else message.content
        features = []
        if has_image:
            features.append('图片')
        if has_link:
            features.append('链接')
        feature_str = f" [{', '.join(features)}]" if features else ""
        logging.getLogger("ai_chat").debug(
            "[MSG #%s] %s: %s%s", channel_name, message.author.display_name, content_preview, feature_str
        )
        
        # 记录
        msg_data = (
            time.time(),
            message.author.id,
            message.content,
            has_image,
            has_link,
            message
        )
        self.recent_messages[context_key].append(msg_data)
        
        # 清理旧消息（保留最近5分钟）
        cutoff = time.time() - (self.RECENT_WINDOW_MINUTES * 60)
        self.recent_messages[context_key] = [
            msg for msg in self.recent_messages[context_key]
            if msg[0] > cutoff
        ]
        
        # 保存到 MongoDB
        if self.message_history_repository:
            asyncio.create_task(
                self.message_history_repository.record(
                    guild_id=guild_id,
                    user_id=message.author.id,
                    content=message.content,
                    has_image=has_image,
                    has_link=has_link,
                    message_id=message.id
                )
            )
        elif self.mongo.enabled:
            asyncio.create_task(
                self.mongo.record_message(
                    guild_id=guild_id,
                    user_id=message.author.id,
                    content=message.content,
                    has_image=has_image,
                    has_link=has_link,
                    message_id=message.id
                )
            )
        
        # Record interaction for profiling and memory
        has_emoji = any(c in message.content for c in ['😀', '😁', '😂', '🤣', '😃', '😄', '😅', '😆', '😊', '😍', '😎', '🤔', '👍', '❤️', '💕', '✨', '🎉', '🔥']) or any(emoji in message.content for emoji in ['（', '！'])
        
        asyncio.create_task(
            self.user_profiler.record_interaction(
                user_id=message.author.id,
                message_content=message.content,
                guild_id=guild_id,
                has_emoji=has_emoji,
                has_image=has_image,
                sentiment=sentiment
            )
        )
        
        # Record to short-term memory if interesting
        if len(message.content) > 20 or has_image or is_mention:
            importance = MemoryImportance.HIGH.value if is_mention else MemoryImportance.MEDIUM.value
            asyncio.create_task(
                self.memory_manager.record_interaction(
                    user_id=message.author.id,
                    content=f"{message.author.display_name}: {message.content[:100]}",
                    importance=importance,
                    context={
                        "guild_id": guild_id,
                        "channel_id": channel_id,
                        "has_image": has_image,
                        "sentiment": sentiment
                    }
                )
            )
        
        if (
            self.services
            and self.services.auto_candidate_learning_enabled
            and self.knowledge_candidate_service
            and not message.author.bot
            and not message.content.startswith((self.services.config.prefix, "!", "/", "."))
            and len(message.content.strip()) >= 5
        ):
            asyncio.create_task(
                self.knowledge_candidate_service.create_from_message(
                    message_content=message.content,
                    guild_id=guild_id,
                    user_id=message.author.id,
                    context={
                        "channel_id": channel_id,
                        "message_id": message.id,
                        "has_image": has_image,
                        "has_link": has_link,
                        "sentiment": sentiment,
                    },
                )
            )
    
    def _init_channel_state(self, context_key: tuple[int, int]):
        """初始化频道状态"""
        if context_key not in self.joke_state:
            self.joke_state[context_key] = {
                'recent_joke': False,
                'cooldown': 0,
                'bot_focus_count': 0,
                'last_reply_time': 0.0
            }
    
    def _update_bot_focus(self, context_key: tuple[int, int], message: discord.Message):
        """更新围绕bot的消息计数"""
        state = self.joke_state[context_key]
        content_lower = message.content.lower()
        
        # 检测消息是否围绕 bot
        is_about_bot = any([
            'mush' in content_lower,
            '菇菇' in content_lower and len(message.content) < 50,  # 短消息提到bot
            self.bot.user.mention in message.content,
        ])
        
        if is_about_bot:
            state['bot_focus_count'] += 1
        else:
            # 不围绕bot，重置计数
            state['bot_focus_count'] = 0
    
    def _is_compliment(self, message: discord.Message) -> bool:
        """检测是否为夸赞/调戏"""
        content = message.content.lower()
        return any(kw in content for kw in self.COMPLIMENT_KEYWORDS)
    
    def _is_joke(self, reply: str) -> bool:
        """检测回复是否为玩梗"""
        reply_lower = reply.lower()
        return any(kw in reply_lower for kw in self.JOKE_KEYWORDS)
    
    def _is_eligible_to_interrupt(self, context_key: tuple[int, int]) -> bool:
        """判断是否有资格考虑插话"""
        # 检查最近消息数量
        if context_key not in self.recent_messages:
            return False
        
        recent = self.recent_messages[context_key]
        if len(recent) < self.MIN_MESSAGES_TO_CONSIDER:
            return False

        return True
    
    async def _interrupt(self, message: discord.Message, *, conv_context=None):
        """执行插话"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        state = self.joke_state[context_key]

        _log = logging.getLogger("ai_chat")
        _log.debug("[INTERRUPT] 准备插话 in guild %s, channel %s", guild_id, channel_id)

        now = time.time()
        last_reply = self.last_reply_times.get(context_key, 0)
        cooldown_remaining = self.REPLY_COOLDOWN_SECONDS - (now - last_reply)

        if cooldown_remaining > 0:
            _log.debug("[COOLDOWN] 回复冷却中 (剩余 %.1fs)", cooldown_remaining)
            return

        if state['bot_focus_count'] >= 3:
            _log.debug("[COOLDOWN] bot_focus_count=%d >= 3，选择沉默", state['bot_focus_count'])
            state['bot_focus_count'] = 0
            return

        if state['cooldown'] > 0:
            _log.debug("[COOLDOWN] 玩梗冷却中 (剩余 %d 次)，选择沉默", state['cooldown'])
            state['cooldown'] -= 1
            return

        thinking_time = random.uniform(2.0, 5.0)
        _log.debug("[THINKING] 思考 %.1fs...", thinking_time)
        await asyncio.sleep(thinking_time)

        # Re-use context already built by on_message if available
        if conv_context is None:
            recent = self.recent_messages.get(context_key, [])
            mood_state = mood_manager.get_mood_state(guild_id)
            bot_state = BotState(
                mood=mood_state.current_mood.value,
                bot_focus_count=state['bot_focus_count'],
                last_reply_time=state['last_reply_time'],
                cooldown_count=state['cooldown'],
                recent_joke=state['recent_joke']
            )
            conv_context = self.context_builder.build_from_message_data(
                message_data=recent[-10:],
                bot_state=bot_state,
                bot_user_id=self.bot.user.id,
                guild_name=message.guild.name if message.guild else None,
                channel_name=message.channel.name if hasattr(message.channel, 'name') else None
            )
        else:
            mood_state = mood_manager.get_mood_state(guild_id)

        # Check if current message has image
        has_image = any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        
        # Select reply style using Reply Generator
        reply_style = self.reply_generator.select_style(
            context=conv_context,
            bot_mood=mood_state.current_mood,
            message_has_image=has_image,
            message_length=len(message.content)
        )
        
        _log.debug("[STYLE] 选择回复风格: %s", reply_style.value)

        await self._enrich_context_for_message(message, conv_context)

        prompt = self.reply_generator.generate_prompt(
            context=conv_context,
            style=reply_style,
            bot_mood=mood_state.current_mood,
            has_image=has_image
        )

        prompt = await self._append_image_descriptions(prompt, message)

        session = await self.sessions.get_session_async(guild_id)

        async with message.channel.typing():
            reply = await self.engine.generate_reply(prompt, session=session)
        await self.sessions.save_session_async(guild_id, session)

        reply = self._post_process_reply(reply)

        if self._is_joke(reply):
            state['recent_joke'] = True
            state['cooldown'] = random.randint(2, 3)
            _log.debug("[COOLDOWN] 检测到玩梗，触发冷却 %d 次", state['cooldown'])

        state['last_reply_time'] = time.time()
        self.last_reply_times[context_key] = time.time()

        mood_manager.apply_bot_reply_cost(guild_id)

        await message.channel.send(reply)
        _log.info("[INTERRUPT] 已插话 (%s): %s", reply_style.value, reply)

    async def _search_and_reply(
        self,
        message: discord.Message,
        query: str,
        conv_context,
    ) -> None:
        """Run a temporary search and reply without writing knowledge."""
        if not self.search_tool_service:
            await self._interrupt(message, conv_context=conv_context)
            return

        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        now = time.time()
        if now - self.last_reply_times.get(context_key, 0) < self.REPLY_COOLDOWN_SECONDS:
            return

        async with message.channel.typing():
            result = await self.search_tool_service.search_for_reply(query, guild_id)

            if not result.ok:
                reply = "我刚查了下，没找到靠谱来源（"
            else:
                conv_context.knowledge_snippets = [
                    *(conv_context.knowledge_snippets or []),
                    result.format_for_prompt(),
                ]
                prompt = self.reply_generator.generate_prompt(
                    context=conv_context,
                    style=ReplyStyle.ENGAGED,
                    bot_mood=mood_manager.get_mood_state(guild_id).current_mood,
                    has_image=False,
                )
                session = await self.sessions.get_session_async(guild_id)
                reply = await self.engine.generate_reply(prompt, session=session)
                await self.sessions.save_session_async(guild_id, session)
                reply = self._post_process_reply(reply)

        self.last_reply_times[context_key] = time.time()
        if context_key in self.joke_state:
            self.joke_state[context_key]['last_reply_time'] = self.last_reply_times[context_key]
        mood_manager.apply_bot_reply_cost(guild_id)
        await message.channel.send(reply)
    
    async def _react_to_message(self, message: discord.Message):
        """执行反应（添加emoji）"""
        guild_id = message.guild.id
        _log = logging.getLogger("ai_chat")

        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        is_question = '?' in message.content or '？' in message.content

        mood_state = mood_manager.get_mood_state(guild_id)
        sentiment = mood_manager.analyze_message_sentiment(message.content)

        reaction_choice = self.reaction_selector.select_reaction(
            message_content=message.content,
            sentiment=sentiment,
            has_image=has_image,
            has_link=has_link,
            bot_mood=mood_state.current_mood,
            is_question=is_question
        )

        try:
            await message.add_reaction(reaction_choice.emoji)
            _log.debug("[REACT] 添加反应: %s - %s", reaction_choice.emoji, reaction_choice.reasoning)
            mood_manager.apply_bot_reply_cost(guild_id, cost=1.0)
        except discord.errors.HTTPException as e:
            _log.warning("[REACT] 无法添加反应: %s", e)
    
    async def _handle_mention(self, message: discord.Message):
        """处理 @ bot 的情况"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        user_id = message.author.id
        
        # 初始化状态
        self._init_channel_state(context_key)
        state = self.joke_state[context_key]
        
        # 初始化 mention 追踪 - 按 channel 维度
        if context_key not in self.recent_mentions:
            self.recent_mentions[context_key] = {}
        if user_id not in self.recent_mentions[context_key]:
            self.recent_mentions[context_key][user_id] = []
        
        # 检查是否为纯@（去除@后内容为空）
        content = message.content.replace(f'<@{self.bot.user.id}>', '').replace(f'<@!{self.bot.user.id}>', '').strip()
        is_empty = len(content) == 0
        
        # 记录这次 mention
        self.recent_mentions[context_key][user_id].append((time.time(), is_empty))
        
        # 清理旧 mention（2分钟内）
        cutoff = time.time() - 120
        self.recent_mentions[context_key][user_id] = [
            m for m in self.recent_mentions[context_key][user_id]
            if m[0] > cutoff
        ]
        
        # 统计最近的纯@次数
        recent_empty_mentions = [
            m for m in self.recent_mentions[context_key][user_id]
            if m[1]  # is_empty
        ]
        delay = random.uniform(3, 8)
        
        _log = logging.getLogger("ai_chat")

        if is_empty and len(recent_empty_mentions) >= self.EMPTY_MENTION_THRESHOLD:
            await asyncio.sleep(delay)
            reply = random.choice(["何意味", "？？？", "？", "要干嘘", "这是何意味"])
            await message.channel.send(reply)
            _log.debug("[INTERRUPT] 连续纯@ 触发特殊反应: %s", reply)
            self.recent_mentions[context_key][user_id] = []
            return

        if is_empty:
            _log.debug("[INTERRUPT] 忽略纯@ from %s", user_id)
            return

        _log.debug("[INTERRUPT] 延迟 %.1fs 回复 mention", delay)
        await asyncio.sleep(delay)

        recent = self.recent_messages.get(context_key, [])
        mood_state = mood_manager.get_mood_state(guild_id)
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )
        conv_context = self.context_builder.build_from_message_data(
            message_data=recent[-10:],
            bot_state=bot_state,
            bot_user_id=self.bot.user.id,
            guild_name=message.guild.name if message.guild else None,
            channel_name=message.channel.name if hasattr(message.channel, 'name') else None
        )
        await self._enrich_context_for_message(message, conv_context)

        if (
            self.services
            and self.services.config.search_action_enabled
            and self.search_tool_service
            and self.brain_planner._should_search(content)
        ):
            await self._search_and_reply(message, content, conv_context)
            return

        memory_context = ""
        if conv_context.memory_snippets:
            memory_context = "\n\n相关记忆：\n" + "\n".join(
                f"- {item}" for item in conv_context.memory_snippets[:3]
            )

        prompt = (
            f"有人 @ 你说：{content}"
            f"{memory_context}\n\n"
            "（像普通群友一样直接回应，15字内。不要装高冷或装没看见，要直接回应内容。"
            "如果用了记忆，要自然地说，不要像在读档案。）"
        )

        prompt = await self._append_image_descriptions(prompt, message)

        session = await self.sessions.get_session_async(guild_id)

        async with message.channel.typing():
            reply = await self.engine.generate_reply(prompt, session=session)
        await self.sessions.save_session_async(guild_id, session)

        reply = self._post_process_reply(reply)

        if self._is_joke(reply):
            state['recent_joke'] = True
            state['cooldown'] = random.randint(2, 3)
            _log.debug("[COOLDOWN] @ 回复中检测到玩梗，触发冷却 %d 次", state['cooldown'])

        state['last_reply_time'] = time.time()

        await message.channel.send(reply)
        _log.info("[INTERRUPT] 回复 mention: %s", reply)

    async def _enrich_context_for_message(self, message: discord.Message, conv_context) -> None:
        guild_id = message.guild.id if message.guild else None
        channel_id = message.channel.id if message.channel else None

        if (
            self.services
            and self.services.config.active_memory_recall
            and self.memory_recall_service
            and guild_id is not None
        ):
            conv_context.memory_snippets = await self.memory_recall_service.retrieve(
                query=message.content,
                user_id=message.author.id,
                guild_id=guild_id,
                channel_id=channel_id,
                limit=self.services.config.memory_recall_limit,
            )

        if guild_id is not None:
            conv_context.knowledge_snippets = await self._get_relevant_knowledge_for_context(
                message.content,
                guild_id,
            )
    
    async def _enrich_record_with_image_desc(
        self, message: discord.Message, context_key: tuple[int, int]
    ) -> None:
        """描述消息里的图片，把描述嵌入 recent_messages 记录，让 planner 和上下文可见。"""
        _log = logging.getLogger("ai_chat")
        image_atts = [
            att for att in message.attachments
            if (att.content_type and att.content_type.startswith("image/"))
            or (att.filename or "").lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp"))
        ]
        if not image_atts:
            return
        descs = []
        for att in image_atts:
            desc = await self.image_describer.describe(att.url)
            if desc:
                descs.append(desc)
        if not descs:
            return
        combined = "；".join(descs)
        # 把描述嵌入 recent_messages 的对应记录
        recent = self.recent_messages.get(context_key, [])
        for i, record in enumerate(recent):
            if record[5].id == message.id:
                ts, uid, content, has_img, has_lnk, msg = record
                enriched = f"{content} [图：{combined}]".strip() if content else f"[图：{combined}]"
                recent[i] = (ts, uid, enriched, has_img, has_lnk, msg)
                _log.debug("[vision] stored description in context: %s", combined)
                break

    async def _append_image_descriptions(self, prompt: str, message: discord.Message) -> str:
        """把图片描述追加到 prompt 末尾。优先复用已缓存的描述，避免重复调 API。"""
        _log = logging.getLogger("ai_chat")
        if not self.image_describer or not self.image_describer.is_available:
            return prompt

        # 优先从 recent_messages 缓存里取（_enrich_record_with_image_desc 已经存过了）
        if message.guild:
            context_key = (message.guild.id, message.channel.id)
            for record in self.recent_messages.get(context_key, []):
                if record[5].id == message.id:
                    content = record[2]
                    start = content.find("[图：")
                    if start != -1:
                        end = content.find("]", start)
                        if end != -1:
                            cached = content[start + 3 : end]
                            prompt += f"\n\n[图片内容：{cached}]"
                            _log.debug("[vision] using cached description: %s", cached)
                            return prompt
                    break

        # 缓存未命中时（如 @mention 路径），直接描述
        image_atts = [
            att for att in message.attachments
            if (att.content_type and att.content_type.startswith("image/"))
            or (att.filename or "").lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp"))
        ]
        _log.debug("[vision] %d image attachment(s) to describe (no cache)", len(image_atts))
        descs = []
        for att in image_atts:
            desc = await self.image_describer.describe(att.url)
            if desc:
                descs.append(desc)
        if descs:
            prompt += f"\n\n[图片内容：{'；'.join(descs)}]"
            _log.debug("[vision] injected fresh description: %s", descs)
        return prompt

    async def _get_relevant_knowledge_for_context(self, message_content: str, guild_id: int) -> List[str]:
        """检索 Knowledge v2 相关知识用于决策和回复 context。
        
        Args:
            message_content: 消息内容
            guild_id: 服务器 ID
            
        Returns:
            知识字符串列表
        """
        if not self.knowledge_service:
            return []
        
        try:
            snippets = await self.knowledge_service.retrieve(
                message_content,
                guild_id,
                limit=3,
            )
            return [snippet.format_for_prompt() for snippet in snippets]
            
        except Exception as e:
            logger = logging.getLogger("ai_chat")
            logger.error(f"Error getting relevant knowledge for context: {e}")
            return []
    
    def _post_process_reply(self, text: str) -> str:
        """后处理回复：去除问号、限制长度、添加口癖"""
        # 去除首尾空白和引号
        text = text.strip().strip("\"\':~")
        
        # 去除句尾的问号（但保留单个问号）
        if len(text) > 1 and (text.endswith('?') or text.endswith('？')):
            text = text[:-1].strip()
        
        # 限制长度：25 字
        if len(text) > 25:
            # 尝试在标点处截断
            for i in range(25, 15, -1):
                if text[i] in '，。！、,. ':
                    text = text[:i]
                    break
            else:
                text = text[:25]
        
        # 去除换行
        text = text.replace('\n', ' ').replace('\r', '')
        
        # 去除多余空格
        text = ' '.join(text.split())
        
        # 注入口癖（40% 概率）
        if random.random() < 0.40:
            k = random.choice(self.tics)
            if not text.endswith(k):
                text = text + k
        
        return text
    
    @commands.command(name="learn")
    async def learn(self, ctx: commands.Context, *, topic: str) -> None:
        """创建一个 Knowledge v2 候选条目，等待管理员审核。
        
        Usage: !learn 舞萌
        """
        if not self.knowledge_candidate_service:
            await ctx.send("知识候选系统还没初始化（")
            return
        
        guild_id = ctx.guild.id if ctx.guild else None
        existing = []
        if self.knowledge_service:
            existing = await self.knowledge_service.retrieve(topic, guild_id, limit=1)
        if existing:
            snippet = existing[0]
            await ctx.send(f"我已经知道「{snippet.title}」了：\n\n{snippet.content}")
            return
        
        await ctx.send(f"我先查一下「{topic}」，学到的内容会等管理员确认。")
        async with ctx.typing():
            candidate = await self.knowledge_candidate_service.create_from_topic(
                topic=topic,
                guild_id=guild_id,
                requested_by=ctx.author.id,
                origin_message=ctx.message.content,
            )
        
        if not candidate:
            await ctx.send("没找到可靠信息，暂时不创建候选（")
            return
        
        await ctx.send(
            f"创建候选了：`{candidate.candidate_id}`\n"
            f"关键词：{candidate.keyword}\n"
            f"分类：{candidate.proposed_domain}/{candidate.proposed_category}\n"
            f"等管理员用 `!kb_approve {candidate.candidate_id}` 确认。"
        )
    
    @commands.command(name="knowledge")
    async def show_knowledge(self, ctx: commands.Context, *, keyword: str) -> None:
        """查看 bot 对某个话题的知识。
        
        Usage: !knowledge 舞萌
        """
        guild_id = ctx.guild.id if ctx.guild else None
        snippets = []
        if self.knowledge_service:
            snippets = await self.knowledge_service.retrieve(keyword, guild_id, limit=3)
        
        if not snippets:
            await ctx.send(f"我还不知道「{keyword}」是什么呢，可以用 !learn {keyword} 让我学习")
            return
        
        lines = []
        for snippet in snippets:
            lines.append(f"「{snippet.title}」\n{snippet.content}")
        
        await ctx.send("\n\n".join(lines))
