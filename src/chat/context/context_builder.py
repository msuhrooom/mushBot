"""Context builder for assembling conversation context for LLM."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Any, Optional
import discord
import logging

logger = logging.getLogger("context_builder")

_MENTION_TOKEN_RE = re.compile(r"<@!?(\d+)>")


def resolve_mention_tokens(
    content: str,
    msg_obj: Optional[discord.Message],
    bot_user_id: Optional[int],
    bot_name: str = "菇菇",
) -> str:
    """把消息里的 <@id> / <@!id> 原始提及替换成可读的名字。

    不替换的话，LLM 看到的是裸的 Discord 数字 ID，既分不清是不是在 @ 自己，
    也分不清在 @ 哪个群友——很容易把"@某个群友"误判成"@我"。
    有 msg_obj（discord.Message）时用它的 `.mentions` 精确解析到每个人的显示名；
    没有 msg_obj（比如从数据库回填的历史）时退化为只认 bot 自己的 ID，
    其余 ID 换成通用的"@某人"，至少不再被误读成在叫菇菇。
    """
    if not content or "<@" not in content:
        return content

    name_by_id: dict[str, str] = {}
    if msg_obj is not None:
        for member in getattr(msg_obj, "mentions", []) or []:
            name_by_id[str(member.id)] = member.display_name
    if bot_user_id is not None:
        name_by_id[str(bot_user_id)] = bot_name

    def _sub(match: "re.Match[str]") -> str:
        uid = match.group(1)
        name = name_by_id.get(uid, "某人")
        return f"@{name}"

    return _MENTION_TOKEN_RE.sub(_sub, content)


@dataclass
class BotState:
    """Bot's current state (mood, focus, etc.)."""
    mood: str = "neutral"  # neutral, happy, tired, excited, annoyed
    bot_focus_count: int = 0  # How many recent messages are about the bot
    last_reply_time: float = 0.0
    cooldown_count: int = 0
    recent_joke: bool = False


@dataclass
class UserContext:
    """Information about a user."""
    user_id: int
    display_name: str
    is_bot_mentioned: bool = False
    relationship: str = "casual"  # casual, friend, new


@dataclass
class MessageContext:
    """Information about a single message."""
    author_name: str
    author_id: int
    content: str
    timestamp: datetime
    has_image: bool = False
    has_link: bool = False
    is_reply_to_bot: bool = False
    quoted_author: Optional[str] = None  # 这条消息是在回复谁（引用/回复功能）
    quoted_preview: Optional[str] = None  # 被回复的那条消息的内容片段

    def to_readable(self, include_time: bool = True, bot_user_id: Optional[int] = None) -> str:
        """Format message for LLM reading.

        Args:
            include_time: Include timestamp prefix
            bot_user_id: Bot's user ID to detect mentions
        """
        time_prefix = f"[{self.timestamp.strftime('%H:%M')}] " if include_time else ""

        # Add special markers
        markers = []
        if self.has_image:
            markers.append("📷")
        if self.has_link:
            markers.append("🔗")

        # Check if message mentions bot (by ID)
        is_bot_mentioned = False
        if bot_user_id:
            is_bot_mentioned = f'<@{bot_user_id}>' in self.content or f'<@!{bot_user_id}>' in self.content

        if self.is_reply_to_bot or is_bot_mentioned:
            markers.append("@菇菇")

        marker_str = f" {' '.join(markers)}" if markers else ""

        # 引用回复前缀：让模型知道这条是针对哪句话说的，而不是凌空冒出来的
        quote_prefix = ""
        if self.quoted_author and self.quoted_preview:
            quote_prefix = f'[回复 {self.quoted_author}: "{self.quoted_preview}"] '

        return f"{time_prefix}{self.author_name}: {quote_prefix}{self.content}{marker_str}"


@dataclass
class ConversationContext:
    """Complete conversation context for LLM."""
    recent_messages: List[MessageContext] = field(default_factory=list)
    current_user: Optional[UserContext] = None
    bot_state: BotState = field(default_factory=BotState)
    guild_name: Optional[str] = None
    channel_name: Optional[str] = None
    bot_user_id: Optional[int] = None  # Bot's Discord user ID
    
    # Additional context (for future use)
    memory_snippets: List[str] = field(default_factory=list)
    knowledge_snippets: List[str] = field(default_factory=list)  # Knowledge from database
    chronicle_snippets: List[str] = field(default_factory=list)  # Notable server events
    speaker_note: str = ""  # 菇菇对当前说话人的一句话印象（member dossier）
    expression_hints: List[str] = field(default_factory=list)
    
    def format_for_prompt(
        self, 
        include_time: bool = True,
        include_context_header: bool = True,
        max_messages: int = 10
    ) -> str:
        """Format the context into a prompt string for LLM.
        
        Args:
            include_time: Include timestamps in messages
            include_context_header: Add header with location/mood info
            max_messages: Maximum messages to include
            
        Returns:
            Formatted context string
        """
        lines = []
        
        # Header with context
        if include_context_header:
            now = datetime.now()
            lines.append(f"时间: {now.strftime('%Y年%m月%d日 %H:%M')}")
            
            if self.guild_name and self.channel_name:
                lines.append(f"地点: {self.guild_name} #{self.channel_name}")
            
            # Bot state
            mood_emoji = {
                "neutral": "😐",
                "happy": "😊", 
                "tired": "😴",
                "excited": "🤩",
                "annoyed": "😒"
            }.get(self.bot_state.mood, "😐")
            
            lines.append(f"你的心情: {self.bot_state.mood} {mood_emoji}")
            
            # Add bot user ID info so planner knows which @ is for the bot
            if self.bot_user_id:
                lines.append(f"你的用户ID: {self.bot_user_id}")
            
            if self.bot_state.bot_focus_count > 0:
                lines.append(f"(最近{self.bot_state.bot_focus_count}条消息在讨论你)")
            
            lines.append("")  # Blank line
        
        # Recent conversation
        messages_to_show = self.recent_messages[-max_messages:]
        
        if messages_to_show:
            lines.append("最近的聊天:")
            for msg in messages_to_show:
                lines.append(msg.to_readable(include_time=include_time, bot_user_id=self.bot_user_id))
            lines.append("")
        
        # Memory snippets (if any)
        if self.memory_snippets:
            lines.append("相关记忆:")
            for memory in self.memory_snippets[:3]:  # Max 3 memories
                lines.append(f"- {memory}")
            lines.append("")
        
        # Knowledge snippets (if any)
        if self.knowledge_snippets:
            lines.append("相关知识:")
            for knowledge in self.knowledge_snippets[:3]:  # Max 3 knowledge items
                lines.append(f"- {knowledge}")
            lines.append("")

        # Chronicle snippets (if any)
        if self.chronicle_snippets:
            lines.append("本群近期大事:")
            for event in self.chronicle_snippets[:2]:  # Max 2 events
                lines.append(f"- {event}")
            lines.append("")

        # Expression hints (if any)
        if self.expression_hints:
            lines.append("表达方式参考（不要生硬使用）:")
            for hint in self.expression_hints[:5]:  # Max 5 hints
                lines.append(f"- {hint}")
            lines.append("")
        
        return "\n".join(lines)


class ContextBuilder:
    """Builder for assembling conversation context from Discord messages."""

    def __init__(self, bot_name: str = "菇菇"):
        self.bot_name = bot_name

    @staticmethod
    def _extract_quote(
        msg_obj: Optional[discord.Message],
    ) -> tuple[Optional[int], Optional[str], Optional[str]]:
        """从消息的回复引用里取出被回复者（id、显示名）和内容预览。

        被回复的消息不一定还在 Discord 的内部缓存里（``resolved`` 可能是 None
        或 ``DeletedReferencedMessage``），取不到就老实放弃，不抛异常、不强行请求 API
        （这里是同步的上下文构建，不方便 await 网络请求）。
        """
        if msg_obj is None or not getattr(msg_obj, "reference", None):
            return None, None, None
        resolved = msg_obj.reference.resolved
        if resolved is None or isinstance(resolved, discord.DeletedReferencedMessage):
            return None, None, None
        author = getattr(resolved, "author", None)
        if author is None:
            return None, None, None
        preview = (resolved.content or "").strip()
        if len(preview) > 40:
            preview = preview[:40] + "…"
        if not preview:
            preview = "[图片/附件]" if getattr(resolved, "attachments", None) else ""
        return author.id, author.display_name, preview or None

    def build_from_discord_messages(
        self,
        messages: List[discord.Message],
        bot_state: BotState,
        bot_user_id: int,
        guild_name: Optional[str] = None,
        channel_name: Optional[str] = None,
        current_user: Optional[discord.User] = None
    ) -> ConversationContext:
        """Build context from Discord message objects.
        
        Args:
            messages: List of recent Discord messages (oldest first)
            bot_state: Current bot state
            bot_user_id: Bot's Discord user ID
            guild_name: Name of the guild/server
            channel_name: Name of the channel
            current_user: The user who triggered this context build
            
        Returns:
            ConversationContext ready for prompt formatting
        """
        message_contexts = []
        
        for msg in messages:
            # Check if message has images
            has_image = any(
                att.content_type and att.content_type.startswith('image/')
                for att in msg.attachments
            )
            
            # Check if message has links
            has_link = 'http://' in msg.content or 'https://' in msg.content

            # Check if replying to bot, and raw @bot-id mention (before token resolution below)
            quoted_author_id, quoted_author, quoted_preview = self._extract_quote(msg)
            is_bot_mentioned = (
                f'<@{bot_user_id}>' in msg.content or f'<@!{bot_user_id}>' in msg.content
            )
            is_reply_to_bot = quoted_author_id == bot_user_id or is_bot_mentioned

            message_contexts.append(MessageContext(
                author_name=msg.author.display_name,
                author_id=msg.author.id,
                content=resolve_mention_tokens(msg.content, msg, bot_user_id, self.bot_name),
                timestamp=msg.created_at,
                has_image=has_image,
                has_link=has_link,
                is_reply_to_bot=is_reply_to_bot,
                quoted_author=quoted_author,
                quoted_preview=quoted_preview,
            ))
        
        # Build user context
        user_ctx = None
        if current_user:
            user_ctx = UserContext(
                user_id=current_user.id,
                display_name=current_user.display_name,
                relationship="casual"  # TODO: Load from database
            )
        
        return ConversationContext(
            recent_messages=message_contexts,
            current_user=user_ctx,
            bot_state=bot_state,
            guild_name=guild_name,
            channel_name=channel_name,
            bot_user_id=bot_user_id
        )
    
    def build_from_message_data(
        self,
        message_data: List[tuple],  # (timestamp, user_id, content, has_image, has_link, msg_obj)
        bot_state: BotState,
        bot_user_id: int,
        guild_name: Optional[str] = None,
        channel_name: Optional[str] = None
    ) -> ConversationContext:
        """Build context from raw message data (from ai_chat cog).
        
        Args:
            message_data: List of message tuples from recent_messages tracking
            bot_state: Current bot state
            bot_user_id: Bot's Discord user ID
            guild_name: Guild name
            channel_name: Channel name
            
        Returns:
            ConversationContext ready for prompt formatting
        """
        message_contexts = []

        for timestamp, user_id, content, has_image, has_link, msg_obj in message_data:
            # Check if replying to bot, and raw @bot-id mention (before token resolution below)
            quoted_author_id, quoted_author, quoted_preview = self._extract_quote(msg_obj)
            is_bot_mentioned = f'<@{bot_user_id}>' in content or f'<@!{bot_user_id}>' in content
            is_reply_to_bot = quoted_author_id == bot_user_id or is_bot_mentioned

            if user_id == bot_user_id:
                author_name = self.bot_name
            elif msg_obj is not None:
                author_name = msg_obj.author.display_name
            else:
                author_name = f"User{user_id}"

            message_contexts.append(MessageContext(
                author_name=author_name,
                author_id=user_id,
                content=resolve_mention_tokens(content, msg_obj, bot_user_id, self.bot_name),
                timestamp=datetime.fromtimestamp(timestamp),
                has_image=has_image,
                has_link=has_link,
                is_reply_to_bot=is_reply_to_bot,
                quoted_author=quoted_author,
                quoted_preview=quoted_preview,
            ))
        
        return ConversationContext(
            recent_messages=message_contexts,
            bot_state=bot_state,
            guild_name=guild_name,
            channel_name=channel_name,
            bot_user_id=bot_user_id
        )
    
    def add_memory_snippets(
        self, 
        context: ConversationContext, 
        memories: List[str]
    ) -> ConversationContext:
        """Add memory snippets to existing context.
        
        Args:
            context: Existing conversation context
            memories: List of memory strings to add
            
        Returns:
            Updated context
        """
        context.memory_snippets = memories
        return context
    
    def add_expression_hints(
        self,
        context: ConversationContext,
        hints: List[str]
    ) -> ConversationContext:
        """Add expression hints to existing context.
        
        Args:
            context: Existing conversation context
            hints: List of expression hint strings
            
        Returns:
            Updated context
        """
        context.expression_hints = hints
        return context
