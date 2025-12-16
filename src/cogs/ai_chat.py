"""AI chat commands with interrupt functionality."""

import time
import random
import asyncio
import logging
import discord
from typing import Optional, List
from discord.ext import commands

from config import Config
from services.ai_engine import AIEngine
from services.session_manager import SessionManager
from services.mongodb_manager import get_mongodb_manager
from services.memory_manager import get_memory_manager, MemoryImportance
from services.user_profiler import get_user_profiler
from services.auto_learner import get_auto_learner
from services.knowledge_router import get_knowledge_router
from chat.context.context_builder import ContextBuilder, BotState
from chat.brain.planner import BrainPlanner, ActionType
from chat.mood.mood_manager import mood_manager
from chat.reaction.reaction_selector import ReactionSelector
from chat.reply.reply_generator import ReplyGenerator, ReplyStyle
from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from chat.knowledge.topics import detect_topic


class AIChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.engine = AIEngine()
        self.sessions = SessionManager(cfg.data_dir)
        self.mongo = get_mongodb_manager()
        self.knowledge_router = get_knowledge_router(self.mongo, self.engine) if self.mongo.enabled else None
        self.memory_manager = get_memory_manager(self.mongo)
        self.user_profiler = get_user_profiler(self.mongo)
        self.auto_learner = get_auto_learner(self.mongo, self.knowledge_router)
        self.context_builder = ContextBuilder(bot_name="菇菇")
        self.brain_planner = BrainPlanner()
        self.reaction_selector = ReactionSelector()
        self.reply_generator = ReplyGenerator(bot_name="菇菇")
        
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
        reply = self.engine.generate_reply(prompt, session=session)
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
        
        # Use Brain Planner to decide if should interrupt
        recent = self.recent_messages.get(context_key, [])
        state = self.joke_state[context_key]  # Get state for this channel
        
        # Build context for planner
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
        
        # Check for relevant knowledge before deciding
        knowledge_snippets = await self._get_relevant_knowledge_for_context(message.content, guild_id)
        if knowledge_snippets:
            conv_context.knowledge_snippets = knowledge_snippets
        
        # Let the brain planner decide
        decision = await self.brain_planner.decide_action(
            context=conv_context,
            is_mentioned=False,  # Already handled above
            fallback_enabled=True
        )
        
        # Log the decision
        print(f"[PLANNER] {decision.action.value} - {decision.reasoning} (confidence: {decision.confidence:.1%})")
        
        # Handle decision: reply, react, or do nothing
        if decision.should_reply():
            await self._interrupt(message)
        elif decision.should_react():
            await self._react_to_message(message)
        else:
            print(f"[PLANNER] Decided not to respond")
    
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
        
        # Console log with channel info
        channel_name = message.channel.name if hasattr(message.channel, 'name') else str(channel_id)
        content_preview = message.content[:50] + '...' if len(message.content) > 50 else message.content
        features = []
        if has_image:
            features.append('图片')
        if has_link:
            features.append('链接')
        feature_str = f" [{', '.join(features)}]" if features else ""
        print(f"[MSG #{channel_name}] {message.author.display_name}: {content_preview}{feature_str}")
        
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
        if self.mongo.enabled:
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
        
        # Auto-learn game terminology (async, non-blocking)
        if len(message.content) > 5:  # Only for messages with substance
            asyncio.create_task(
                self.auto_learner.analyze_and_learn(
                    message_content=message.content,
                    user_id=message.author.id,
                    guild_id=guild_id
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
    
    def _roll_interrupt_chance(self, message: discord.Message) -> bool:
        """根据消息特征计算插话概率"""
        chance = self.BASE_INTERRUPT_CHANCE
        modifiers = [f"基础={chance*100:.0f}%"]
        
        # 图片消息：+10%
        has_image = any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        if has_image:
            chance += 0.10
            modifiers.append("+图片10%")
        
        # 包含链接：+10%
        if 'http://' in message.content or 'https://' in message.content:
            chance += 0.10
            modifiers.append("+链接10%")
        
        # 长消息（>30字）：+10%
        if len(message.content) > 30:
            chance += 0.10
            modifiers.append("+长文10%")
        
        # 分享语气关键词：+10%
        share_keywords = ['今天', '刚刚', '我发现', '分享', '看到', '遇到']
        matched_keywords = [kw for kw in share_keywords if kw in message.content]
        if matched_keywords:
            chance += 0.10
            modifiers.append(f"+分享词5%({matched_keywords[0]})")
        
        # 最大概率限制在 60%
        original_chance = chance
        chance = min(chance, 0.60)
        if original_chance > 0.60:
            modifiers.append(f"(限制到25%)")
        
        # 随机判定
        roll = random.random()
        result = roll < chance
        
        # Log 概率计算
        modifier_str = " ".join(modifiers)
        result_str = "✓ 插话" if result else "✗ 不插话"
        print(f"[PROB] {modifier_str} = {chance*100:.1f}% | roll={roll:.3f} → {result_str}")
        
        return result
    
    async def _interrupt(self, message: discord.Message):
        """执行插话"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        state = self.joke_state[context_key]
        
        print(f"[INTERRUPT] 准备插话 in guild {guild_id}, channel {channel_id}")
        
        # 检查回复冷却 (10秒) - 按 channel 维度
        now = time.time()
        last_reply = self.last_reply_times.get(context_key, 0)
        cooldown_remaining = self.REPLY_COOLDOWN_SECONDS - (now - last_reply)
        
        if cooldown_remaining > 0:
            print(f"[COOLDOWN] 回复冷却中 (剩余 {cooldown_remaining:.1f}秒)")
            return
        
        # 检查围绕bot过多 → 沉默
        if state['bot_focus_count'] >= 3:
            print(f"[COOLDOWN] bot_focus_count={state['bot_focus_count']} >= 3，选择沉默")
            state['bot_focus_count'] = 0  # 重置
            return
        
        # 检查玩梗冷却
        if state['cooldown'] > 0:
            print(f"[COOLDOWN] 玩梗冷却中 (剩余 {state['cooldown']} 次)，选择沉默")
            state['cooldown'] -= 1
            return
        
        # 思考时间 (2-5秒) - 模拟人类反应速度
        thinking_time = random.uniform(2.0, 5.0)
        print(f"[THINKING] 思考 {thinking_time:.1f}秒...")
        await asyncio.sleep(thinking_time)
        
        # 提取最近消息 - 使用 channel 维度
        recent = self.recent_messages.get(context_key, [])
        
        # Get current mood
        mood_state = mood_manager.get_mood_state(guild_id)
        
        # Build rich context using Context Builder
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )
        
        conv_context = self.context_builder.build_from_message_data(
            message_data=recent[-10:],  # Last 10 messages
            bot_state=bot_state,
            bot_user_id=self.bot.user.id,
            guild_name=message.guild.name if message.guild else None,
            channel_name=message.channel.name if hasattr(message.channel, 'name') else None
        )
        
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
        
        print(f"[STYLE] 选择回复风格: {reply_style.value}")
        
        # Check for relevant knowledge to inject
        knowledge_context = await self._get_relevant_knowledge(message.content)
        
        # Generate style-specific prompt
        prompt = self.reply_generator.generate_prompt(
            context=conv_context,
            style=reply_style,
            bot_mood=mood_state.current_mood,
            has_image=has_image
        )
        
        # Inject knowledge if available
        if knowledge_context:
            prompt = f"{prompt}\n\n补充知识：{knowledge_context}\n（自然地融入回复中，不要生硬地说教）"
        
        # 使用 guild_id 作为 session（每个频道独立会话）
        session = await self.sessions.get_session_async(guild_id)
        
        # 显示"正在输入" + 调用 AI 生成回复
        async with message.channel.typing():
            reply = self.engine.generate_reply(prompt, session=session)
        await self.sessions.save_session_async(guild_id, session)
        
        # 后处理：去除句尾问号，限制长度
        reply = self._post_process_reply(reply)
        
        # 检测是否为玩梗 → 触发冷却
        if self._is_joke(reply):
            state['recent_joke'] = True
            state['cooldown'] = random.randint(2, 3)  # 2-3次冷却
            print(f"[COOLDOWN] 检测到玩梗，触发冷却 {state['cooldown']} 次")
        
        # Update timestamps - 按 channel 维度
        state['last_reply_time'] = time.time()
        self.last_reply_times[context_key] = time.time()
        
        # Apply energy cost for replying
        mood_manager.apply_bot_reply_cost(guild_id)
        
        await message.channel.send(reply)
        print(f"[INTERRUPT] 已插话 ({reply_style.value}): {reply}")
    
    async def _react_to_message(self, message: discord.Message):
        """执行反应（添加emoji）"""
        guild_id = message.guild.id
        
        print(f"[REACT] 准备添加反应 in guild {guild_id}")
        
        # Get message features
        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        is_question = '?' in message.content or '？' in message.content
        
        # Get current mood and sentiment
        mood_state = mood_manager.get_mood_state(guild_id)
        sentiment = mood_manager.analyze_message_sentiment(message.content)
        
        # Select appropriate reaction
        reaction_choice = self.reaction_selector.select_reaction(
            message_content=message.content,
            sentiment=sentiment,
            has_image=has_image,
            has_link=has_link,
            bot_mood=mood_state.current_mood,
            is_question=is_question
        )
        
        # Add reaction to message
        try:
            await message.add_reaction(reaction_choice.emoji)
            print(f"[REACT] 添加反应: {reaction_choice.emoji} - {reaction_choice.reasoning}")
            
            # Apply small energy cost for reacting (less than replying)
            mood_manager.apply_bot_reply_cost(guild_id, cost=1.0)  # 1 energy vs 3 for replies
            
        except discord.errors.HTTPException as e:
            print(f"[REACT] 无法添加反应: {e}")
    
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
        
        # 如果连续纯@达到阈值，触发特殊反应
        if is_empty and len(recent_empty_mentions) >= self.EMPTY_MENTION_THRESHOLD:
            await asyncio.sleep(delay)
            reply = random.choice(["何意味", "？？？", "？", "要干嘘", "这是何意味"])
            await message.channel.send(reply)
            print(f"[INTERRUPT] 连续纯@ 触发特殊反应: {reply}")
            # 清空该用户的 mention 记录，避免持续触发
            self.recent_mentions[context_key][user_id] = []
            return
        
        # 纯@不回复（但不是连续多次的情况）
        if is_empty:
            print(f"[INTERRUPT] 忽略纯@ from {user_id}")
            return
        
        # 正常@且有内容，必定回复
        # 延迟回复 (3-8秒)
        print(f"[INTERRUPT] 延迟 {delay:.1f}s 回复 mention")
        await asyncio.sleep(delay)
        
        # 构建 prompt
        prompt = f"有人 @ 你说：{content}\n\n（像普通群友一样直接回应，15字内。不要装高冷或装没看见，要直接回应内容。）"
        
        # 使用 guild_id 作为 session
        session = await self.sessions.get_session_async(guild_id)
        
        # 显示"正在输入" + 调用 AI 生成回复
        async with message.channel.typing():
            reply = self.engine.generate_reply(prompt, session=session)
        await self.sessions.save_session_async(guild_id, session)
        
        # 后处理
        reply = self._post_process_reply(reply)
        
        # 检测是否为玩梗 → 触发冷却
        if self._is_joke(reply):
            state['recent_joke'] = True
            state['cooldown'] = random.randint(2, 3)
            print(f"[COOLDOWN] @ 回复中检测到玩梗，触发冷却 {state['cooldown']} 次")
        
        state['last_reply_time'] = time.time()
        
        await message.channel.send(reply)
        print(f"[INTERRUPT] 回复 mention: {reply}")
    
    async def _get_relevant_knowledge_for_context(self, message_content: str, guild_id: int) -> List[str]:
        """检索相关知识用于决策 context。
        
        Args:
            message_content: 消息内容
            guild_id: 服务器 ID
            
        Returns:
            知识字符串列表
        """
        if not self.mongo or not self.mongo.enabled:
            return []
        
        try:
            # Extract potential keywords from message (Chinese words 2-4 chars)
            import re
            potential_keywords = re.findall(r'[\u4e00-\u9fff]{2,4}', message_content)
            
            if not potential_keywords:
                return []
            
            # Search knowledge base with extracted keywords
            results = await self.mongo.search_knowledge(potential_keywords[:5])  # Top 5 keywords
            
            # Filter by guild_id
            if guild_id:
                results = [
                    r for r in results 
                    if r.get('guild_id') == str(guild_id) or r.get('is_global', False)
                ]
            
            if results:
                knowledge_snippets = []
                for result in results[:3]:  # Max 3 knowledge items
                    topic = result.get('topic', '')
                    knowledge_text = result.get('knowledge', '')
                    if topic and knowledge_text:
                        knowledge_snippets.append(f"{topic}: {knowledge_text}")
                        print(f"[KNOWLEDGE] Found: {topic}")
                return knowledge_snippets
            
            return []
            
        except Exception as e:
            logger = logging.getLogger("ai_chat")
            logger.error(f"Error getting relevant knowledge for context: {e}")
            return []
    
    async def _get_relevant_knowledge(self, message_content: str) -> Optional[str]:
        """检索相关知识用于回复。
        
        Args:
            message_content: 消息内容
            
        Returns:
            知识字符串或 None
        """
        if not self.mongo or not self.mongo.enabled:
            return None
        
        try:
            # Extract potential terms from message (reuse auto_learner logic)
            from chat.knowledge.topics import detect_topic
            
            # Detect game context first
            game_context = self.auto_learner._detect_game_context(message_content)
            if not game_context:
                return None
            
            # Extract terms
            potential_terms = self.auto_learner._extract_potential_terms(message_content, game_context)
            if not potential_terms:
                return None
            
            # Check if we have knowledge about any of these terms
            for term in potential_terms[:3]:  # Check up to 3 terms
                knowledge = await self.mongo.get_knowledge(term.lower())
                if knowledge:
                    print(f"[KNOWLEDGE] Found knowledge for: {term}")
                    return f"「{knowledge.get('topic', term)}」{knowledge.get('knowledge', '')}"
            
            return None
            
        except Exception as e:
            logger = logging.getLogger("ai_chat")
            logger.error(f"Error getting relevant knowledge: {e}")
            return None
    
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
        """让 bot 学习某个话题。
        
        Usage: !learn 舞萌
        """
        # Check if topic is a game topic
        topic_info = detect_topic(topic)
        
        if not topic_info:
            await ctx.send("这个话题我还不支持学习呢，只能学游戏相关的东西（")
            return
        
        keyword, topic_name, search_query = topic_info
        
        # Check if already know about this
        existing = await self.mongo.get_knowledge(keyword)
        if existing:
            last_learned = existing.get('learned_at')
            use_count = existing.get('use_count', 0)
            await ctx.send(f"我已经知道「{topic_name}」了，用过 {use_count} 次\n\n{existing['knowledge']}")
            return
        
        # Show "thinking" indicator
        await ctx.send(f"让我学习一下「{topic_name}」...")
        
        # Learn the topic (with guild_id)
        guild_id = ctx.guild.id if ctx.guild else None
        knowledge_searcher = KnowledgeSearcher(mongo_manager=self.mongo, guild_id=guild_id)
        async with ctx.typing():
            knowledge = await knowledge_searcher.learn_topic(search_query)
        
        if not knowledge:
            await ctx.send("学习失败了，可能是搜不到相关信息（")
            return
        
        # Save to MongoDB
        success = await self.mongo.save_knowledge(
            topic=topic_name,
            keyword=keyword,
            knowledge=knowledge.summary,
            sources=knowledge.sources[:3]  # Keep top 3 sources
        )
        
        if success:
            await ctx.send(f"学到了！现在我知道「{topic_name}」了：\n\n{knowledge.summary}")
        else:
            await ctx.send("学到了但是保存失败了（")
    
    @commands.command(name="knowledge")
    async def show_knowledge(self, ctx: commands.Context, *, keyword: str) -> None:
        """查看 bot 对某个话题的知识。
        
        Usage: !knowledge 舞萌
        """
        knowledge = await self.mongo.get_knowledge(keyword)
        
        if not knowledge:
            await ctx.send(f"我还不知道「{keyword}」是什么呢，可以用 !learn {keyword} 让我学习")
            return
        
        topic = knowledge.get('topic', keyword)
        summary = knowledge.get('knowledge', '')
        use_count = knowledge.get('use_count', 0)
        learned_at = knowledge.get('learned_at', '')
        
        await ctx.send(
            f"「{topic}」\n\n"
            f"{summary}\n\n"
            f"使用次数：{use_count}"
        )
