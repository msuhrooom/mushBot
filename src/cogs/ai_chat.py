"""AI chat commands with interrupt functionality."""

import re
import time
import random
import asyncio
import logging
from collections import OrderedDict

import discord
from discord.ext import commands

from config import Config
from services.ai_engine import AIEngine
from services.session_manager import SessionManager
from services.mongodb_manager import get_mongodb_manager
from services.memory_manager import get_memory_manager, MemoryImportance
from services.user_profiler import get_user_profiler
from services.app_services import AppServices
from services.knowledge_v2 import KnowledgeService, KnowledgeCandidateService
from chat.agent import AgentInput, AgentOutcome, AgentOutcomeKind, AgentRuntime, AgentTrace
from chat.context.context_builder import BotState, resolve_mention_tokens
from chat.mood.mood_manager import mood_manager


class AIChatCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        cfg: Config,
        services: AppServices | None = None,
    ) -> None:
        self.bot = bot
        self.bot_name = "菇菇"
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
        self.agent_runtime: AgentRuntime | None = services.agent_runtime if services else None
        if self.agent_runtime:
            self.agent_runtime.post_process_reply = self._post_process_reply
        self.brain_mode = getattr(cfg, "brain_mode", "shadow")
        # 注意：故意不把 legacy 的 _post_process_reply 接到 brain——它会硬截断到 25 字，
        # 会毁掉 brain 想要的较长回复（被追问时的硬核解释、复读+卖萌）。
        # brain 自己已在循环内去 emoji，短不短交给人设把控。
        self.image_describer = services.image_describer if services else None
        self.followup_service = getattr(services, "followup_service", None) if services else None
        self.followup_enabled = getattr(cfg, "followup_enabled", False) and self.followup_service is not None
        
        # 最近消息追踪 ((guild_id, channel_id) -> list of (timestamp, user_id, content, has_image, has_link, message))
        self.recent_messages: dict[tuple[int, int], list] = {}
        
        # @ 追踪 ((guild_id, channel_id) -> (user_id -> list of (timestamp, is_empty_content)))
        self.recent_mentions: dict[tuple[int, int], dict[int, list]] = {}
        
        # 玩梗控制状态 ((guild_id, channel_id) -> state)
        self.joke_state: dict[tuple[int, int], dict] = {}  # {recent_joke: bool, cooldown: int, bot_focus_count: int, last_reply_time: float}
        
        # 配置
        self.RECENT_WINDOW_MINUTES = 5  # 最近消息窗口：5分钟
        self.MIN_MESSAGES_TO_CONSIDER = 2  # 最少需要2条人类消息
        self.EMPTY_MENTION_THRESHOLD = 3  # 连续纯@达到这个次数触发特殊反应
        self.tics = ["（", "！"]

        # 上下文回填：频道刚安静过（5分钟窗口里没攒够消息），尤其是突然被 @ 时，
        # 内存里的 recent_messages 太薄，菇菇看不到"安静之前"聊了什么。
        # 不够这个数就临时向 Discord 要更早的频道历史垫进上下文（只用于这一次生成，
        # 不改 self.recent_messages，不影响插话冷却/资格判断那套 5 分钟窗口逻辑）。
        self.CONTEXT_BACKFILL_MIN_MESSAGES = 5
        self.CONTEXT_BACKFILL_FETCH_LIMIT = 12

        # 插话回复冷却（按 channel 维度，@ 不受限）；可在 .env 用 REPLY_COOLDOWN_SECONDS 调
        self.REPLY_COOLDOWN_SECONDS = getattr(cfg, "reply_cooldown_seconds", 90)
        self.last_reply_times: dict[tuple[int, int], float] = {}  # (guild_id, channel_id) -> timestamp

        # 连续插话惩罚：同一频道连续 ambient 回复（不含 @）会让下一次冷却指数拉长，
        # 逼出"活跃时接几句、之后明显安静一段"的节奏，而不是只要频道活跃就每次冷却一到就接话。
        # 冷却到底安静够久（AMBIENT_STREAK_RESET_IDLE_SECONDS）会把 streak 清零，重新按基础冷却算。
        self.AMBIENT_STREAK_MULTIPLIER = 2.0
        self.AMBIENT_STREAK_MAX_COOLDOWN_SECONDS = 20 * 60  # 惩罚封顶 20 分钟，避免指数爆炸到几小时
        self.AMBIENT_STREAK_RESET_IDLE_SECONDS = 15 * 60  # 安静 15 分钟以上视为一段新对话，streak 清零
        self.ambient_streak: dict[tuple[int, int], int] = {}  # (guild_id, channel_id) -> 连续 ambient 回复次数

        # mention 连续应答节流：@ /回复她的消息走 check_cooldown=False，天然不计入
        # ambient_streak、也不受冷却约束（"该答的不算多嘴"）——但短时间内被连续 cue
        # 很多次（比如有人一张张甩图、每张都 @ 她）完全不设防，会变成逐条点评的解说员。
        # 这里加一条平行的软+硬两层节流：软的喂进 prompt 当提示（见 brain_runtime.
        # MENTION_STREAK_HINT_THRESHOLD），硬的是下面这个极短地板冷却，只拦住病态连发，
        # 正常的 1 对 1 来回答不会碰到。答文字 +1，选 react/沉默就清零（自己收住立刻解禁）。
        self.MENTION_STREAK_HARD_CAP = 6
        self.MENTION_STREAK_FLOOR_COOLDOWN_SECONDS = 15
        self.MENTION_STREAK_RESET_IDLE_SECONDS = 5 * 60  # 比 ambient 的 15 分钟短，连发节奏更快
        self.mention_streak: dict[tuple[int, int], int] = {}  # (guild_id, channel_id) -> 连续 mention 回复次数
        self.last_mention_reply_times: dict[tuple[int, int], float] = {}

        # 回复去抖：同一频道短时间内来了好几条都会触发回复的消息，各自独立调一次
        # LLM、各自发送，会炸出好几条互不相关、像抢麦的回复。这里记"这个频道当前
        # 最新一条触发了回复决策的消息 id"：真要处理的 mention、真要调 LLM 的 ambient
        # 都登记成自己；_handle_agent_outcome 发送之前再查一次，已经不是最新就放弃。
        # 三条规则保证"攒成一次回应"不会变成"把该答的丢掉"：
        #   1. 冲着她来的消息优先：有 mention 正在处理时，后到的 ambient 不登记、不单独
        #      决策（见 _mentions_in_flight）——它已经进了 recent_messages，mention
        #      那次回应看得到它。否则一条真 @ 的提问会被别人随口一句话顶掉。
        #   2. mention 顶掉 mention 时，被顶掉那条的内容由新的那条带着一起回应
        #      （见 _unanswered_mentions → AgentInput.carried_mentions）。
        #   3. 不会真去处理的 mention（被忽略的纯 @、被地板冷却挡住的）不登记，
        #      免得它自己不答、还把前面在等的那条顶掉。
        self._pending_reply_latest: dict[tuple[int, int], int] = {}
        self._mentions_in_flight: dict[tuple[int, int], int] = {}
        # (timestamp, message_id, "说话人: 内容")，只保留 CARRIED_MENTION_MAX_AGE_SECONDS 内的
        self._unanswered_mentions: dict[tuple[int, int], list[tuple[float, int, str]]] = {}
        self.CARRIED_MENTION_MAX_AGE_SECONDS = 60

        # 被闸门丢掉的触发也写一条 trace（kind=dropped），不然线上查不出"她为什么没回"。
        self.trace_recorder = getattr(services, "agent_trace_recorder", None) if services else None

        # 统一发送闸门：记录"已回应过的消息 id"，防止多条异步路径对同一条消息各发一遍。
        # OrderedDict 当有界 LRU 用（够大覆盖并发窗口即可）。
        self._responded_message_ids: "OrderedDict[int, None]" = OrderedDict()
        self._RESPONDED_CACHE_MAX = 1000
        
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

        # 后台查找消息中涉及的本群 lore 词条，把简短注释嵌入记录
        # 让后续消息处理（包括表情/emoji 触发的回复）也能看到相关 lore
        if self.knowledge_service:
            asyncio.create_task(self._enrich_record_with_lore(message, context_key))

        # 后台检测"将来要回访的事"（待会去超市 / 明天考试…），命中则排程；
        # 走旁路、不影响下面的回复决策，所以菇菇可以本条沉默但暗暗记下回访。
        # live 模式下 brain 的 schedule_followup 只在"菇菇真的开口处理这条"时才有机会触发，
        # 被沉默放过的消息收不到回访——所以这条轻量检测在 live 模式同样要跑，做兜底。
        # 与 brain 那路靠 followup_service 的"同人近 N 秒已排"护栏互斥，避免一件事排两条。
        if self.followup_enabled and self.followup_service:
            asyncio.create_task(self._maybe_schedule_followup(message))

        # 检查是否 @ bot（含直接打名字"菇菇"，等效于被 @——很多人图省事只打名字）
        if self._is_bot_mentioned(message):
            await self._handle_mention(message)
            return
        
        # 初始化状态
        self._init_channel_state(context_key)
        
        # 更新 bot_focus_count
        self._update_bot_focus(context_key, message)
        
        # 判断是否考虑插话 (minimum message count check)
        if not self._is_eligible_to_interrupt(context_key):
            return
        
        recent = await self._get_context_messages(context_key, message)
        state = self.joke_state[context_key]  # Get state for this channel

        now = time.time()
        self._maybe_reset_ambient_streak(context_key, now)
        if now - self.last_reply_times.get(context_key, 0) < self._effective_reply_cooldown(context_key):
            return

        if self._mentions_in_flight.get(context_key, 0) > 0:
            self._note_drop(message, "deferred_to_pending_mention", trigger_type="ambient")
            return

        mood_state = mood_manager.get_mood_state(guild_id)
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )
        # 登记成这个频道当前最新一条触发了回复决策的消息——给 _handle_agent_outcome
        # 发送前的去抖检查用（见 __init__ 里 _pending_reply_latest 的注释）。
        self._pending_reply_latest[context_key] = message.id
        outcome = await self.agent_runtime.handle_message(
            self._agent_input_from_message(message, is_mentioned=False),
            recent_messages=recent,
            bot_state=bot_state,
            typing_fn=message.channel.typing,
        )
        await self._handle_agent_outcome(message, outcome, context_key)

    def _agent_input_from_message(
        self,
        message: discord.Message,
        *,
        is_mentioned: bool,
        content_override: str | None = None,
        trigger_type: str = "ambient",
        mention_streak: int = 0,
        carried_mentions: list[str] | None = None,
    ) -> AgentInput:
        has_image = len(message.attachments) > 0 and any(
            att.content_type and att.content_type.startswith('image/')
            for att in message.attachments
        )
        has_link = 'http://' in message.content or 'https://' in message.content
        content = message.content if content_override is None else content_override
        # 剥完 @菇菇 前缀后，内容里可能还剩别的群友的 <@id>；统一解析成可读名字，
        # 不然 LLM 拿到裸 ID 容易把"@别人"误判成"@我"（见 context_builder.resolve_mention_tokens）。
        content = resolve_mention_tokens(content, message, self.bot.user.id, self.bot_name)
        return AgentInput(
            guild_id=message.guild.id,
            channel_id=message.channel.id,
            user_id=message.author.id,
            bot_user_id=self.bot.user.id,
            content=content,
            message_id=message.id,
            guild_name=message.guild.name if message.guild else None,
            channel_name=message.channel.name if hasattr(message.channel, 'name') else None,
            user_name=message.author.display_name,
            is_mentioned=is_mentioned,
            has_image=has_image,
            has_link=has_link,
            message_length=len(content),
            trigger_type=trigger_type,
            mention_streak=mention_streak,
            carried_mentions=list(carried_mentions or []),
        )

    def _note_unanswered_mention(
        self, context_key: tuple[int, int], message: discord.Message, content: str
    ) -> None:
        now = time.time()
        readable = resolve_mention_tokens(content, message, self.bot.user.id, self.bot_name)
        entries = [
            e for e in self._unanswered_mentions.get(context_key, [])
            if now - e[0] < self.CARRIED_MENTION_MAX_AGE_SECONDS
        ]
        entries.append((now, message.id, f"{message.author.display_name}: {readable}"))
        self._unanswered_mentions[context_key] = entries

    def _carried_mentions(self, context_key: tuple[int, int], own_message_id: int) -> list[str]:
        """这个频道里还没被回应过的其他 mention（被本条顶掉的那些），交给本条一起回应。"""
        now = time.time()
        return [
            text for ts, message_id, text in self._unanswered_mentions.get(context_key, [])
            if message_id != own_message_id and now - ts < self.CARRIED_MENTION_MAX_AGE_SECONDS
        ]

    def _note_drop(
        self,
        message: discord.Message,
        reason: str,
        *,
        trigger_type: str,
        reply_text: str = "",
        reaction: str = "",
    ) -> None:
        """记一次"触发了但被闸门丢掉"：日志 + trace，都不影响主流程。"""
        logging.getLogger("ai_chat").info(
            "[gate] dropped %s trigger message_id=%s reason=%s", trigger_type, message.id, reason
        )
        if not self.trace_recorder:
            return
        try:
            self.trace_recorder.record(
                AgentTrace(
                    trigger_type=trigger_type,
                    input={
                        "guild_id": message.guild.id,
                        "channel_id": message.channel.id,
                        "user_id": message.author.id,
                        "content": message.content,
                        "is_mentioned": trigger_type == "mention",
                    },
                    decision={"action": "dropped", "reasoning": reason},
                    outcome={
                        "kind": "dropped",
                        "should_send": False,
                        "reply_text": reply_text,
                        "reaction": reaction,
                        "failure_reason": reason,
                    },
                )
            )
        except Exception as exc:
            logging.getLogger("ai_chat").warning("[gate] drop trace failed: %s", exc)

    def _maybe_reset_mention_streak(self, context_key: tuple[int, int], now: float) -> None:
        """安静够久（MENTION_STREAK_RESET_IDLE_SECONDS）就把连续 mention 回复计数清零。"""
        last = self.last_mention_reply_times.get(context_key, 0.0)
        if last and now - last >= self.MENTION_STREAK_RESET_IDLE_SECONDS:
            self.mention_streak[context_key] = 0

    def _mention_floor_blocked(self, context_key: tuple[int, int], now: float) -> bool:
        """被连续 cue 到硬阈值以上、且离上次 mention 回复还不到地板冷却时间，就先跳过。

        只拦病态连发（短时间内十几条），正常的 1 对 1 问答不会碰到这个阈值；
        跳过时不调用 LLM，省一次不会被采用的调用。
        """
        self._maybe_reset_mention_streak(context_key, now)
        if self.mention_streak.get(context_key, 0) < self.MENTION_STREAK_HARD_CAP:
            return False
        last = self.last_mention_reply_times.get(context_key, 0.0)
        return now - last < self.MENTION_STREAK_FLOOR_COOLDOWN_SECONDS

    def _maybe_reset_ambient_streak(self, context_key: tuple[int, int], now: float) -> None:
        """安静够久（AMBIENT_STREAK_RESET_IDLE_SECONDS）就把连续插话计数清零。"""
        last = self.last_reply_times.get(context_key, 0.0)
        if last and now - last >= self.AMBIENT_STREAK_RESET_IDLE_SECONDS:
            self.ambient_streak[context_key] = 0

    def _effective_reply_cooldown(self, context_key: tuple[int, int]) -> float:
        """按连续 ambient 回复次数指数拉长冷却，封顶 AMBIENT_STREAK_MAX_COOLDOWN_SECONDS。"""
        streak = self.ambient_streak.get(context_key, 0)
        cooldown = self.REPLY_COOLDOWN_SECONDS * (self.AMBIENT_STREAK_MULTIPLIER ** streak)
        return min(cooldown, self.AMBIENT_STREAK_MAX_COOLDOWN_SECONDS)

    def _claim_reply(
        self,
        message_id: int,
        context_key: tuple[int, int],
        *,
        check_cooldown: bool = True,
        set_cooldown: bool = True,
    ) -> bool:
        """统一发送闸门：原子地决定"本次是否真的发送"。

        同步、中间无 await，在单线程事件循环里天然原子——并发协程不会交错执行它，
        所以"检查 + 占位"不会被打断，杜绝了"早检查晚设置"的竞态。

        三层保证：
          1. 每条消息最多被回应一次（防一条消息回好几遍）；
          2. 同频道两次回复间隔 ≥ 冷却（防多条消息瞬间刷屏）；
             mention 走 check_cooldown=False 豁免检查，但仍占位让别的路径让步。
          3. 冷却本身随"连续插话次数"指数拉长（见 _effective_reply_cooldown），
             防止只要频道活跃就每次冷却一到就接话——这条硬约束不依赖模型自觉。
        返回 True 表示可以发；False 表示应放弃本次发送。
        """
        now = time.time()
        # 第 1 层：这条消息已经有路径回应过了
        if message_id in self._responded_message_ids:
            return False
        # 第 2/3 层：频道冷却，随连续插话次数指数拉长
        if check_cooldown:
            self._maybe_reset_ambient_streak(context_key, now)
            if now - self.last_reply_times.get(context_key, 0.0) < self._effective_reply_cooldown(context_key):
                return False
        # 占位（同步生效，后到的并发回复立刻能看到）
        self._responded_message_ids[message_id] = None
        if len(self._responded_message_ids) > self._RESPONDED_CACHE_MAX:
            self._responded_message_ids.popitem(last=False)  # 丢最旧的
        if set_cooldown:
            self.last_reply_times[context_key] = now
            if check_cooldown:
                # 只有真正受冷却约束的 ambient 回复才计入连续插话次数；
                # @ 提及（check_cooldown=False）是"该答的"，不算她主动多嘴。
                self.ambient_streak[context_key] = self.ambient_streak.get(context_key, 0) + 1
        return True

    async def _handle_agent_outcome(
        self,
        message: discord.Message,
        outcome: AgentOutcome,
        context_key: tuple[int, int],
        *,
        is_mention: bool = False,
    ) -> None:
        _log = logging.getLogger("ai_chat")
        # 发送前最后把关：等 LLM 调用这段时间里，这个频道可能又来了更新的触发消息
        # （不管走的是 mention 还是 ambient 路径），那条会把 _pending_reply_latest
        # 改成指向它自己——这时这条已经过期，放弃发送，交给最新那条去统一回应。
        trigger_type = "mention" if is_mention else "ambient"
        if self._pending_reply_latest.get(context_key) != message.id:
            # 只在真的有东西被丢掉时留痕；本来就决定沉默的不用记。
            # 被顶掉的 mention 还留在 _unanswered_mentions 里，由顶掉它的那条带着回应。
            if outcome.should_send:
                self._note_drop(
                    message,
                    "superseded_after_generation",
                    trigger_type=trigger_type,
                    reply_text=outcome.reply_text,
                    reaction=outcome.reaction,
                )
            return
        if outcome.decision:
            _log.debug(
                "[AGENT] %s - %s (confidence: %.0f%%)",
                outcome.decision.action.value,
                outcome.decision.reasoning,
                outcome.decision.confidence * 100,
            )

        if outcome.kind == AgentOutcomeKind.FAILED:
            _log.warning("[AGENT] failed: %s", outcome.failure_reason)
            return

        if is_mention:
            # 这次决策看过了到目前为止所有冲着她来的消息，不管选择说话还是沉默都算处理过了。
            self._unanswered_mentions.pop(context_key, None)

        if outcome.kind == AgentOutcomeKind.NO_REPLY or not outcome.should_send:
            # 被 cue 时主动选择沉默：自己收住了，立刻解除 mention 连发限制。
            if is_mention:
                self.mention_streak[context_key] = 0
            return

        guild_id = message.guild.id
        state = self.joke_state[context_key]
        if outcome.kind == AgentOutcomeKind.REACT and outcome.reaction:
            # 表情反应：只受"每条消息一次"约束，不占用文字冷却（表情很轻）
            if not self._claim_reply(
                message.id, context_key, check_cooldown=False, set_cooldown=False
            ):
                return
            try:
                await message.add_reaction(outcome.reaction)
                mood_manager.apply_bot_reply_cost(guild_id, cost=1.0)
            except discord.errors.HTTPException as exc:
                _log.warning("[AGENT] cannot add reaction: %s", exc)
            # 用 react 代替文字也是"收住了"，同样解除 mention 连发限制。
            if is_mention:
                self.mention_streak[context_key] = 0
            return

        if outcome.kind == AgentOutcomeKind.REPLY and outcome.reply_text:
            # 闸门：生成可能耗时数秒，发送前才原子占位；被别的路径抢先就放弃，避免重复回复。
            # mention 是直接被叫，豁免冷却检查，但仍占位让 ambient/ack 让步。
            if not self._claim_reply(
                message.id, context_key, check_cooldown=not is_mention
            ):
                self._note_drop(
                    message,
                    "claim_refused_already_responded_or_cooldown",
                    trigger_type=trigger_type,
                    reply_text=outcome.reply_text,
                )
                return
            if self._is_joke(outcome.reply_text):
                state['recent_joke'] = True
                state['cooldown'] = random.randint(2, 3)
            state['last_reply_time'] = time.time()
            mood_manager.apply_bot_reply_cost(guild_id)
            sent = await message.channel.send(outcome.reply_text)
            self._record_bot_message(context_key, outcome.reply_text, sent)
            if is_mention:
                now = time.time()
                self.mention_streak[context_key] = self.mention_streak.get(context_key, 0) + 1
                self.last_mention_reply_times[context_key] = now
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
    
    def _append_and_trim(self, context_key: tuple[int, int], msg_data: tuple) -> None:
        """把一条消息记录追加进最近消息列表，并清理 5 分钟窗口外的旧记录。"""
        self.recent_messages.setdefault(context_key, []).append(msg_data)
        cutoff = time.time() - (self.RECENT_WINDOW_MINUTES * 60)
        self.recent_messages[context_key] = [
            msg for msg in self.recent_messages[context_key]
            if msg[0] > cutoff
        ]

    async def _get_context_messages(
        self, context_key: tuple[int, int], message: discord.Message
    ) -> list:
        """拿到喂给 agent 的消息历史：内存 5 分钟窗口太薄时，临时向 Discord 要更早的频道历史垫进来。

        只在"这次生成要用的列表"上拼接，不写回 self.recent_messages——插话资格判断
        （_is_eligible_to_interrupt）和冷却那套逻辑依然只认 5 分钟窗口，互不影响。
        """
        recent = self.recent_messages.get(context_key, [])
        if len(recent) >= self.CONTEXT_BACKFILL_MIN_MESSAGES:
            return recent

        history_fn = getattr(message.channel, "history", None)
        if history_fn is None:
            return recent  # 测试用的假 channel / 不支持历史的频道类型：原样返回

        known_ids = {m[5].id for m in recent if m[5] is not None}
        backfilled: list[tuple] = []
        try:
            async for hist in history_fn(
                limit=self.CONTEXT_BACKFILL_FETCH_LIMIT, before=message
            ):
                if hist.id in known_ids:
                    continue
                if hist.author.bot and hist.author.id != self.bot.user.id:
                    continue  # 别的 bot 的消息不算对话上下文
                if not hist.content.strip() and not hist.attachments:
                    continue
                if hist.content.startswith(('!', '/', '.')):
                    continue
                has_image = len(hist.attachments) > 0 and any(
                    att.content_type and att.content_type.startswith('image/')
                    for att in hist.attachments
                )
                has_link = 'http://' in hist.content or 'https://' in hist.content
                backfilled.append((
                    hist.created_at.timestamp(), hist.author.id, hist.content,
                    has_image, has_link, hist,
                ))
        except Exception as exc:
            # 回填是锦上添花，任何失败（权限不足、假 channel、API 异常）都不该拖垮主流程。
            logging.getLogger("ai_chat").warning("[context] 回填频道历史失败: %s", exc)
            return recent

        if not backfilled:
            return recent

        backfilled.reverse()  # history(before=) 默认新→旧，翻成旧→新跟 recent 对齐
        merged = backfilled + recent
        merged.sort(key=lambda m: m[0])
        logging.getLogger("ai_chat").debug(
            "[context] 回填了 %d 条历史消息（原有 %d 条）", len(backfilled), len(recent)
        )
        return merged

    def _record_bot_message(
        self, context_key: tuple[int, int], content: str, sent_message: discord.Message
    ) -> None:
        """把菇菇自己发出的消息也记进 recent_messages，让后续上下文看得到她刚说过什么。

        不记的话，上下文里只有人类说的话，菇菇等于对自己刚说出口的话完全失忆——
        容易在短时间内把同一件事再感叹一遍，或接不上自己上一句的话头。
        """
        msg_data = (time.time(), self.bot.user.id, content, False, False, sent_message)
        self._append_and_trim(context_key, msg_data)

    def _record_message(self, message: discord.Message):
        """记录消息到最近消息列表"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)

        # Analyze sentiment and update mood (still guild-wide)
        sentiment = mood_manager.analyze_message_sentiment(message.content)
        is_compliment = any(kw in message.content for kw in self.COMPLIMENT_KEYWORDS)
        is_mention = self._is_bot_mentioned(message)
        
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
        self._append_and_trim(context_key, msg_data)
        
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
    
    def _strip_bot_mention(self, content: str) -> str:
        """去掉消息里对菇菇自己的 @（<@id> / <@!id>），首尾留白也一并清掉。"""
        for token in (f"<@{self.bot.user.id}>", f"<@!{self.bot.user.id}>"):
            content = content.replace(token, "")
        return content.strip()

    def _is_named_mention(self, content: str) -> bool:
        """消息文字里直接出现"菇菇"这个名字，视为等效于被 @。

        很多人叫她时图省事，只打名字不真的 @（Discord 客户端里 @ 要选中才生效），
        之前只认真 @ 会让这类"菇菇快点说这是谁"式的直接喊话被当成 ambient 漏过。
        """
        return self.bot_name in content

    def _is_bot_mentioned(self, message: discord.Message) -> bool:
        """判断这条消息是不是在喊菇菇：真 @ 或者文字里直接打了她的名字。"""
        return self.bot.user in message.mentions or self._is_named_mention(message.content)

    async def _maybe_schedule_followup(self, message: discord.Message):
        """后台检测消息里是否有值得回访的将来计划，命中则排程一条回访。

        先剥掉对菇菇自己的 @（否则会被精度护栏误判成"对别人说的"），再交给
        FollowupService 做纯规则检测。失败只记日志，绝不影响主消息流程。
        """
        content = self._strip_bot_mention(message.content)
        if not content:
            return

        # Phase 4：先看这条是不是在汇报"之前提过的事已办完"，是就撤掉对应回访
        try:
            cancelled = await self.followup_service.note_report_back(
                text=content,
                guild_id=message.guild.id,
                user_id=message.author.id,
            )
            if cancelled:
                logging.getLogger("ai_chat").info(
                    "[followup] %s reported back, cancelled %s",
                    message.author.display_name, cancelled,
                )
        except Exception:
            logging.getLogger("ai_chat").exception("[followup] note_report_back failed")

        try:
            result = await self.followup_service.detect_and_schedule(
                text=content,
                guild_id=message.guild.id,
                channel_id=message.channel.id,
                user_id=message.author.id,
                user_name=message.author.display_name,
                source_message_id=message.id,
            )
        except Exception:
            logging.getLogger("ai_chat").exception("[followup] detect_and_schedule failed")
            return

        if result.entry:
            logging.getLogger("ai_chat").info(
                "[followup] scheduled %s (%s) from %s, due %s",
                result.entry.entry_id, result.entry.kind,
                message.author.display_name, result.entry.due_at.isoformat(),
            )

        # 当场鼓励一句（"考试加油菇！"）：检测到值得鼓励的事时 LLM 才会给 ack。
        # live 模式下让 brain 独占"说话"——检测只静默排程，不抢着当场冒泡，
        # 否则会在 brain 选择沉默的消息上突然开口，破坏 brain 的发言控制。
        if result.immediate_ack and self.brain_mode != "live":
            await self._send_immediate_ack(message, result.immediate_ack)

    async def _send_immediate_ack(self, message: discord.Message, ack: str) -> None:
        """当场对触发回访的消息回一句鼓励。

        被 @ 的消息交给 mention 处理器回（别和它抢）；其余情况走统一发送闸门，
        闸门保证同一条消息不会既被 ack 又被插话各回一遍。
        """
        if self._is_bot_mentioned(message):
            return
        context_key = (message.guild.id, message.channel.id)
        if not self._claim_reply(message.id, context_key):
            return
        try:
            sent = await message.reply(ack, mention_author=False)
        except discord.HTTPException as exc:
            logging.getLogger("ai_chat").warning("[followup] ack send failed: %s", exc)
            return
        self._record_bot_message(context_key, ack, sent)
        mood_manager.apply_bot_reply_cost(message.guild.id)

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
    
    async def _handle_mention(self, message: discord.Message):
        """处理 @ bot 的情况"""
        guild_id = message.guild.id
        channel_id = message.channel.id
        context_key = (guild_id, channel_id)
        user_id = message.author.id

        # 初始化状态
        self._init_channel_state(context_key)

        # 初始化 mention 追踪 - 按 channel 维度
        if context_key not in self.recent_mentions:
            self.recent_mentions[context_key] = {}
        if user_id not in self.recent_mentions[context_key]:
            self.recent_mentions[context_key][user_id] = []
        
        # 检查是否为纯@（去除@后内容为空）
        content = self._strip_bot_mention(message.content)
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

        # 下面三个分支在各自的第一个 await 之前都是同步的；"登记成最新"必须留在
        # 这段同步区里，后到的触发才能立刻看到并顶掉/让路。
        if is_empty and len(recent_empty_mentions) >= self.EMPTY_MENTION_THRESHOLD:
            self._pending_reply_latest[context_key] = message.id
            await asyncio.sleep(delay)
            if self._pending_reply_latest.get(context_key) != message.id:
                _log.debug("[INTERRUPT] 有更新的 mention 到达，放弃这条纯@刷屏触发")
                return
            if not self._claim_reply(message.id, context_key, check_cooldown=False):
                return
            reply = random.choice(["何意味", "？？？", "？", "要干嘘", "这是何意味"])
            sent = await message.channel.send(reply)
            self._record_bot_message(context_key, reply, sent)
            _log.debug("[INTERRUPT] 连续纯@ 触发特殊反应: %s", reply)
            self.recent_mentions[context_key][user_id] = []
            return

        if is_empty:
            _log.debug("[INTERRUPT] 忽略纯@ from %s", user_id)
            return

        # 被连续 cue 到硬阈值以上、且还在地板冷却内，先跳过——只拦病态连发，
        # 正常 1 对 1 问答不会碰到（见 MENTION_STREAK_HARD_CAP）。
        if self._mention_floor_blocked(context_key, time.time()):
            self._note_drop(message, "mention_floor_cooldown", trigger_type="mention")
            return

        self._pending_reply_latest[context_key] = message.id
        self._note_unanswered_mention(context_key, message, content)
        self._mentions_in_flight[context_key] = self._mentions_in_flight.get(context_key, 0) + 1
        try:
            await self._answer_mention(message, content, context_key, delay)
        finally:
            self._mentions_in_flight[context_key] -= 1

    async def _answer_mention(
        self,
        message: discord.Message,
        content: str,
        context_key: tuple[int, int],
        delay: float,
    ) -> None:
        guild_id = message.guild.id
        state = self.joke_state[context_key]
        logging.getLogger("ai_chat").debug("[INTERRUPT] 延迟 %.1fs 回复 mention", delay)
        await asyncio.sleep(delay)

        if self._pending_reply_latest.get(context_key) != message.id:
            # 延迟这几秒里又来了更新的 mention：让它去回应，本条的内容它会通过
            # carried_mentions 带上，攒成一次回应而不是各答各的。
            self._note_drop(message, "superseded_by_newer_mention", trigger_type="mention")
            return

        recent = await self._get_context_messages(context_key, message)
        mood_state = mood_manager.get_mood_state(guild_id)
        bot_state = BotState(
            mood=mood_state.current_mood.value,
            bot_focus_count=state['bot_focus_count'],
            last_reply_time=state['last_reply_time'],
            cooldown_count=state['cooldown'],
            recent_joke=state['recent_joke']
        )

        outcome = await self.agent_runtime.handle_message(
            self._agent_input_from_message(
                message,
                is_mentioned=True,
                content_override=content,
                trigger_type="mention",
                mention_streak=self.mention_streak.get(context_key, 0),
                carried_mentions=self._carried_mentions(context_key, message.id),
            ),
            recent_messages=recent,
            bot_state=bot_state,
            typing_fn=message.channel.typing,
        )
        await self._handle_agent_outcome(message, outcome, context_key, is_mention=True)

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

    async def _enrich_record_with_lore(
        self, message: discord.Message, context_key: tuple[int, int]
    ) -> None:
        """如果消息里提到本群 lore 词条，把简短注释嵌入 recent_messages，让后续对话可见。

        类比图片描述的处理方式：把「柚子是xx群成员的昵称」这样的注释附在消息记录后面，
        这样即使触发回复的是表情等非文字消息，聊天历史里也已经携带了 lore 解释。
        """
        if not self.knowledge_service:
            return
        # 只对含汉字（或至少2个非空格字符）的消息查询，纯表情/纯英文跳过
        if not re.search(r'[一-鿿]{2,}', message.content):
            return
        guild_id = message.guild.id if message.guild else None
        try:
            snippets = await self.knowledge_service.retrieve(message.content, guild_id, limit=5)
        except Exception:
            return
        lore_hits = [s for s in snippets if s.category.lower() == "lore"]
        if not lore_hits:
            return
        # 构建简短注释，例如：（柚子是xxx群成员昵称；蘑菇是xxx）
        parts = []
        for s in lore_hits[:2]:
            keyword = s.title.removesuffix(f" ({s.category})")
            preview = s.content[:60].rstrip("，。！, ")
            parts.append(f"{keyword}是{preview}")
        annotation = "（" + "；".join(parts) + "）"
        # 嵌入 recent_messages 对应记录
        recent = self.recent_messages.get(context_key, [])
        for i, record in enumerate(recent):
            if record[5].id == message.id:
                ts, uid, content, has_img, has_lnk, msg = record
                enriched = f"{content} {annotation}".strip()
                recent[i] = (ts, uid, enriched, has_img, has_lnk, msg)
                logging.getLogger("ai_chat").debug(
                    "[lore] annotated message → %s", annotation
                )
                break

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

        text = self._soften_rejecting_reply(text)
        
        # 注入口癖（40% 概率）
        if random.random() < 0.40:
            k = random.choice(self.tics)
            if not text.endswith(k):
                text = text + k
        
        return text

    @staticmethod
    def _soften_rejecting_reply(text: str) -> str:
        rejecting_patterns = [
            "我不管了",
            "随便你",
            "别烦我",
            "你爱吃就吃",
            "你爱怎样怎样",
            "关我什么事",
        ]
        if not any(pattern in text for pattern in rejecting_patterns):
            return text

        if "吃" in text:
            return "行行行，算你会吃"
        if "烦" in text or "不管" in text:
            return "行吧行吧，我接着看"
        return "行吧，算你有理"
    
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
