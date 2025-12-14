"""AI chat commands with interrupt functionality."""

import time
import random
import asyncio
import discord
from discord.ext import commands

from config import Config
from services.ai_engine import AIEngine
from services.session_manager import SessionManager


class AIChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.engine = AIEngine()
        self.sessions = SessionManager(cfg.data_dir)
        
        # 最近消息追踪 (guild_id -> list of (timestamp, user_id, content, has_image, has_link, message))
        self.recent_messages: dict[int, list] = {}
        
        # @ 追踪 (guild_id -> (user_id -> list of (timestamp, is_empty_content)))
        self.recent_mentions: dict[int, dict[int, list]] = {}
        
        # 玩梗控制状态 (guild_id -> state)
        self.joke_state: dict[int, dict] = {}  # {recent_joke: bool, cooldown: int, bot_focus_count: int, last_reply_time: float}
        
        # 配置
        self.COOLDOWN = 20 
        self.RECENT_WINDOW_MINUTES = 5  # 最近消息窗口：5分钟
        self.MIN_MESSAGES_TO_CONSIDER = 2  # 最少需要2条人类消息
        self.BASE_INTERRUPT_CHANCE = 0.20  # 基础插话概率：20%
        self.EMPTY_MENTION_THRESHOLD = 3  # 连续纯@达到这个次数触发特殊反应
        self.TRIGGER_KEYWORDS = ['菇菇', '蘑菇', '舞萌', "吗", "怎么", "什么"]  # 触发关键词：必定回复
        self.tics = ["（", "喵", "！", "哇哈哈"]
        
        # 玩梗检测关键词
        self.JOKE_KEYWORDS = ['bug', '舞萌', '出勤', '菜']
        
        # 被夸/调戏检测关键词
        self.COMPLIMENT_KEYWORDS = ['太强了', '强', '厉害', '牛逼', '大神']

    @commands.command(name="ai")
    async def ask(self, ctx: commands.Context, *, prompt: str) -> None:
        """Reply with a simple AI-generated response."""
        session = self.sessions.get_session(ctx.author.id)
        reply = self.engine.generate_reply(prompt, session=session)
        self.sessions.save_session(ctx.author.id, session)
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
        
        # 记录消息
        self._record_message(message)
        
        # 检查是否 @ bot
        if self.bot.user in message.mentions:
            await self._handle_mention(message)
            return
        
        # 初始化状态
        self._init_guild_state(guild_id)
        
        # 更新 bot_focus_count
        self._update_bot_focus(guild_id, message)
        
        # 检查触发关键词（必定回复）
        if self._has_trigger_keyword(message):
            print(f"[TRIGGER] 检测到触发关键词，必定回复")
            await self._interrupt(message)
            return
        
        # 检查一对一对话（75%概率回复）
        if self._is_one_on_one_conversation(guild_id, message):
            if random.random() < 0.75:
                print(f"[TRIGGER] 检测到一对一对话，75%概率触发回复")
                await self._interrupt(message)
                return
            else:
                print(f"[TRIGGER] 检测到一对一对话，但25%概率未触发")
                return
        
        # 判断是否考虑插话
        if not self._is_eligible_to_interrupt(guild_id):
            return
        
        # 判断是否通过随机概率
        if not self._roll_interrupt_chance(message):
            return
        
        # 通过所有检查，准备插话
        await self._interrupt(message)
    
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
        
        if guild_id not in self.recent_messages:
            self.recent_messages[guild_id] = []
        
        # 检测特征
        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        
        # Console log
        content_preview = message.content[:50] + '...' if len(message.content) > 50 else message.content
        features = []
        if has_image:
            features.append('图片')
        if has_link:
            features.append('链接')
        feature_str = f" [{', '.join(features)}]" if features else ""
        print(f"[MSG] {message.author.display_name}: {content_preview}{feature_str}")
        
        # 记录
        msg_data = (
            time.time(),
            message.author.id,
            message.content,
            has_image,
            has_link,
            message
        )
        self.recent_messages[guild_id].append(msg_data)
        
        # 清理旧消息（保留最近5分钟）
        cutoff = time.time() - (self.RECENT_WINDOW_MINUTES * 60)
        self.recent_messages[guild_id] = [
            msg for msg in self.recent_messages[guild_id]
            if msg[0] > cutoff
        ]
    
    def _init_guild_state(self, guild_id: int):
        """初始化频道状态"""
        if guild_id not in self.joke_state:
            self.joke_state[guild_id] = {
                'recent_joke': False,
                'cooldown': 0,
                'bot_focus_count': 0,
                'last_reply_time': 0.0
            }
    
    def _update_bot_focus(self, guild_id: int, message: discord.Message):
        """更新围绕bot的消息计数"""
        state = self.joke_state[guild_id]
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
    
    def _has_trigger_keyword(self, message: discord.Message) -> bool:
        """检查消息是否包含触发关键词"""
        content = message.content.lower()
        for keyword in self.TRIGGER_KEYWORDS:
            if keyword in content:
                return True
        return False
    
    def _is_one_on_one_conversation(self, guild_id: int, message: discord.Message) -> bool:
        """检测是否是用户与bot的一对一对话"""
        if guild_id not in self.recent_messages:
            return False
        
        recent = self.recent_messages[guild_id]
        if len(recent) < 3:
            return False
        
        # 获取最近3条非bot消息
        last_3_messages = recent[-3:]
        
        # 检查是否都来自同一个用户
        user_ids = [msg_data[1] for msg_data in last_3_messages]
        if len(set(user_ids)) != 1:
            return False
        
        # 这个用户就是当前消息的作者
        target_user_id = message.author.id
        if user_ids[0] != target_user_id:
            return False
        
        # 检查bot是否在这期间有回复过
        # 通过检查 last_reply_time 是否在这些消息的时间范围内
        state = self.joke_state.get(guild_id)
        if not state:
            return False
        
        last_reply = state.get('last_reply_time', 0.0)
        if last_reply == 0.0:
            return False
        
        # 检查bot的回复是否在这3条消息之间
        oldest_msg_time = last_3_messages[0][0]  # timestamp
        newest_msg_time = last_3_messages[-1][0]
        
        # 如果bot在这段时间内回复过，说明是一对一对话
        return oldest_msg_time <= last_reply <= newest_msg_time
    
    def _is_compliment(self, message: discord.Message) -> bool:
        """检测是否为夸赞/调戏"""
        content = message.content.lower()
        return any(kw in content for kw in self.COMPLIMENT_KEYWORDS)
    
    def _is_joke(self, reply: str) -> bool:
        """检测回复是否为玩梗"""
        reply_lower = reply.lower()
        return any(kw in reply_lower for kw in self.JOKE_KEYWORDS)
    
    def _is_eligible_to_interrupt(self, guild_id: int) -> bool:
        """判断是否有资格考虑插话"""
        # 检查最近消息数量
        if guild_id not in self.recent_messages:
            return False
        
        recent = self.recent_messages[guild_id]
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
        state = self.joke_state[guild_id]
        
        print(f"[INTERRUPT] 准备插话 in guild {guild_id}")
        
        # 检查围绕bot过多 → 沉默
        if state['bot_focus_count'] >= 3:
            print(f"[COOLDOWN] bot_focus_count={state['bot_focus_count']} >= 3，选择沉默")
            state['bot_focus_count'] = 0  # 重置
            return
        
        # 检查玩梗冷却
        forbid_joke = state['cooldown'] > 0
        if forbid_joke:
            print(f"[COOLDOWN] 玩梗冷却中 (剩余 {state['cooldown']} 次)，选择沉默")
            state['cooldown'] -= 1
            return
        
        # 提取最近 1-3 条消息
        recent = self.recent_messages.get(guild_id, [])
        
        # 构建消息上下文
        context_lines = []
        for msg_data in recent[-3:]:
            timestamp, user_id, content, has_image, has_link, msg_obj = msg_data
            author_name = msg_obj.author.display_name
            if content:
                context_lines.append(f"{author_name}: {content}")
        
        # 检测当前消息是否有图片
        has_image = any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        
        # 构建 prompt（仅针对当前消息做图片提示，不做图片分析）
        if has_image:
            context = "（群友发了一张图片）"
            if context_lines:
                context += f"\n{context_lines[-1]}"
            prompt = f"{context}\n\n随口评价一句（不要分析画面，不要问问题，像扫了一眼顺口说，15字内）"
        else:
            context = "\n".join(context_lines)
            prompt = f"最近的聊天：\n{context}\n\n（你看到了，顺口插一句话，像普通群友随意评价，不超过25字，不问问题）"
        # 使用 guild_id 作为 session（每个频道独立会话）
        session = self.sessions.get_session(guild_id)
        
        # 显示"正在输入" + 调用 AI 生成回复
        async with message.channel.typing():
            reply = self.engine.generate_reply(prompt, session=session)
        self.sessions.save_session(guild_id, session)
        
        # 后处理：去除句尾问号，限制长度
        reply = self._post_process_reply(reply)
        
        # 检测是否为玩梗 → 触发冷却
        if self._is_joke(reply):
            state['recent_joke'] = True
            state['cooldown'] = random.randint(2, 3)  # 2-3次冷却
            print(f"[COOLDOWN] 检测到玩梗，触发冷却 {state['cooldown']} 次")
        
        state['last_reply_time'] = time.time()
        
        await message.channel.send(reply)
        print(f"[INTERRUPT] 已插话: {reply}")
    
    async def _handle_mention(self, message: discord.Message):
        """处理 @ bot 的情况"""
        guild_id = message.guild.id
        user_id = message.author.id
        
        # 初始化状态
        self._init_guild_state(guild_id)
        state = self.joke_state[guild_id]
        
        # 初始化 mention 追踪
        if guild_id not in self.recent_mentions:
            self.recent_mentions[guild_id] = {}
        if user_id not in self.recent_mentions[guild_id]:
            self.recent_mentions[guild_id][user_id] = []
        
        # 检查是否为纯@（去除@后内容为空）
        content = message.content.replace(f'<@{self.bot.user.id}>', '').replace(f'<@!{self.bot.user.id}>', '').strip()
        is_empty = len(content) == 0
        
        # 记录这次 mention
        self.recent_mentions[guild_id][user_id].append((time.time(), is_empty))
        
        # 清理旧 mention（2分钟内）
        cutoff = time.time() - 120
        self.recent_mentions[guild_id][user_id] = [
            m for m in self.recent_mentions[guild_id][user_id]
            if m[0] > cutoff
        ]
        
        # 统计最近的纯@次数
        recent_empty_mentions = [
            m for m in self.recent_mentions[guild_id][user_id]
            if m[1]  # is_empty
        ]
        delay = random.uniform(3, 8)
        
        # 如果连续纯@达到阈值，触发特殊反应
        if is_empty and len(recent_empty_mentions) >= self.EMPTY_MENTION_THRESHOLD:
            await asyncio.sleep(delay)
            reply = random.choice(["何意味", "？？？", "？", "要干嘛", "这是何意味"])
            await message.channel.send(reply)
            print(f"[INTERRUPT] 连续纯@ 触发特殊反应: {reply}")
            # 清空该用户的 mention 记录，避免持续触发
            self.recent_mentions[guild_id][user_id] = []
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
        prompt = f"有人 @ 你说：{content}\n\n（像普通群友一样随口回一句，别正经回答，也别强行扯到蘑菇。如果对方邀请你做什么，就直接回应那件事本身，15字内）"
        
        # 使用 guild_id 作为 session
        session = self.sessions.get_session(guild_id)
        
        # 显示"正在输入" + 调用 AI 生成回复
        async with message.channel.typing():
            reply = self.engine.generate_reply(prompt, session=session)
        self.sessions.save_session(guild_id, session)
        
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
        
        # 注入口癖（25% 概率）
        if random.random() < 0.4:
            k = random.choice(self.tics)
            if not text.endswith(k):
                text = text + k
        
        return text
