"""Reply Generator - Generates human-like responses with different styles."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
import random
from chat.mood.mood_manager import Mood
from chat.context.context_builder import ConversationContext
from chat.prompts.builder import PromptBuilder


class ReplyStyle(Enum):
    """Different reply styles the bot can use."""
    CASUAL = "casual"           # Short, relaxed, natural
    ENGAGED = "engaged"         # Interested, longer, thoughtful
    FUNNY = "funny"             # Humorous, playful, memes
    SUPPORTIVE = "supportive"   # Encouraging, helpful
    SARCASTIC = "sarcastic"     # Witty, teasing
    MINIMAL = "minimal"         # Very brief, one-word or emoji


@dataclass
class ReplyConfig:
    """Configuration for generating a reply."""
    style: ReplyStyle
    max_length: int
    allow_questions: bool = False
    personality_traits: list[str] = None
    
    def __post_init__(self):
        if self.personality_traits is None:
            self.personality_traits = []


class ReplyGenerator:
    """Generates human-like responses with different styles.
    
    This breaks down the large monolithic prompt into smaller,
    style-specific prompts that feel more natural and varied.
    """
    
    def __init__(self, bot_name: str = "菇菇"):
        """Initialize the reply generator.
        
        Args:
            bot_name: Name of the bot
        """
        self.bot_name = bot_name
        
        # Use PromptBuilder for modular prompts
        self.prompt_builder = PromptBuilder(bot_name=bot_name)
    
    def select_style(
        self,
        context: ConversationContext,
        bot_mood: Mood,
        message_has_image: bool = False,
        message_length: int = 0
    ) -> ReplyStyle:
        """Select appropriate reply style based on context.
        
        Args:
            context: Conversation context
            bot_mood: Current bot mood
            message_has_image: Whether message has an image
            message_length: Length of the message
            
        Returns:
            Selected ReplyStyle
        """
        # Mood-based style preferences
        mood_style_map = {
            Mood.EXCITED: [ReplyStyle.ENGAGED, ReplyStyle.FUNNY, ReplyStyle.CASUAL],
            Mood.HAPPY: [ReplyStyle.CASUAL, ReplyStyle.ENGAGED, ReplyStyle.SUPPORTIVE],
            Mood.TIRED: [ReplyStyle.MINIMAL, ReplyStyle.CASUAL],
            Mood.ANNOYED: [ReplyStyle.SARCASTIC, ReplyStyle.MINIMAL],
            Mood.SHY: [ReplyStyle.CASUAL, ReplyStyle.MINIMAL],
            Mood.NEUTRAL: [ReplyStyle.CASUAL, ReplyStyle.ENGAGED]
        }
        
        # Get mood preferences
        preferred_styles = mood_style_map.get(bot_mood, [ReplyStyle.CASUAL])
        
        # Context-based adjustments
        if message_has_image:
            # Images often get brief reactions
            preferred_styles = [ReplyStyle.CASUAL, ReplyStyle.FUNNY, ReplyStyle.MINIMAL]
        
        if message_length > 100:
            # Long messages deserve engaged responses
            if ReplyStyle.ENGAGED not in preferred_styles:
                preferred_styles.append(ReplyStyle.ENGAGED)
        
        # Check last message content for hints
        if context.recent_messages:
            last_msg = context.recent_messages[-1].content.lower()
            
            # Funny keywords
            if any(kw in last_msg for kw in ['哈哈', '笑', '草', 'lol']):
                if ReplyStyle.FUNNY not in preferred_styles:
                    preferred_styles.insert(0, ReplyStyle.FUNNY)
            
            # Question marks - be more engaged
            if '?' in last_msg or '？' in last_msg:
                if ReplyStyle.ENGAGED not in preferred_styles:
                    preferred_styles.insert(0, ReplyStyle.ENGAGED)
            
            # Sad/problem keywords
            if any(kw in last_msg for kw in ['难受', '不行', '失败', '难过', '累']):
                if ReplyStyle.SUPPORTIVE not in preferred_styles:
                    preferred_styles.insert(0, ReplyStyle.SUPPORTIVE)
        
        # Weighted random selection
        return random.choice(preferred_styles)
    
    def generate_prompt(
        self,
        context: ConversationContext,
        style: ReplyStyle,
        bot_mood: Mood,
        has_image: bool = False
    ) -> str:
        """Generate a style-specific prompt.
        
        Args:
            context: Conversation context
            style: Reply style to use
            bot_mood: Current bot mood
            has_image: Whether current message has an image
            
        Returns:
            Formatted prompt string
        """
        # Use PromptBuilder to generate modular prompt
        return self.prompt_builder.build_reply_prompt(
            context=context,
            style=style.value,  # Convert enum to string
            mood=bot_mood.value,  # Convert enum to string
            has_image=has_image
        )
    
    def should_use_minimal_style(
        self,
        bot_energy: float,
        recent_reply_count: int
    ) -> bool:
        """Check if bot should use minimal style due to fatigue.
        
        Args:
            bot_energy: Current bot energy level
            recent_reply_count: Number of recent replies
            
        Returns:
            True if should use minimal style
        """
        # Low energy = minimal style
        if bot_energy < 30:
            return True
        
        # Too many recent replies = get lazy
        if recent_reply_count >= 5:
            return True
        
        return False
