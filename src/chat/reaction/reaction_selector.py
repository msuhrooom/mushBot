"""Reaction Selector - Chooses appropriate emoji reactions based on message context."""

from dataclasses import dataclass
from typing import Optional
import random
from chat.mood.mood_manager import Mood


@dataclass
class ReactionChoice:
    """A chosen reaction with reasoning."""
    emoji: str
    reasoning: str


class ReactionSelector:
    """Selects appropriate emoji reactions based on message context and bot mood.
    
    This component chooses reactions that feel natural and match the bot's personality.
    Reactions are less invasive than text replies but still show engagement.
    """
    
    def __init__(self):
        """Initialize the reaction selector with emoji mappings."""
        
        # Sentiment-based reactions
        self.positive_reactions = ['👍', '😊', '🎉', '✨', '💯', '🔥', '👌']
        self.negative_reactions = ['😅', '😢', '💀', '😭', '🤔']
        self.neutral_reactions = ['👀', '🤔', '😮', '📌']
        
        # Content-based reactions
        self.funny_reactions = ['😂', '🤣', '💀', '🔥']
        self.surprise_reactions = ['😲', '😮', '👀', '‼️']
        self.agreement_reactions = ['👍', '✅', '💯', '👌']
        self.confusion_reactions = ['🤔', '❓', '😵', '🤨']
        
        # Image/media reactions
        self.image_reactions = ['👀', '😮', '🔥', '👍', '✨']
        self.link_reactions = ['👀', '🔖', '📌']
        
        # Mood-based reaction modifiers
        self.mood_reactions = {
            Mood.EXCITED: ['🎉', '🔥', '✨', '💯', '🤩'],
            Mood.HAPPY: ['😊', '👍', '😄', '🙂'],
            Mood.TIRED: ['😴', '💤', '🥱'],
            Mood.ANNOYED: ['😒', '🙄', '💢'],
            Mood.SHY: ['😳', '👉👈', '☺️'],
            Mood.NEUTRAL: ['👀', '🤔', '👌']
        }
    
    def select_reaction(
        self,
        message_content: str,
        sentiment: float = 0.0,
        has_image: bool = False,
        has_link: bool = False,
        bot_mood: Mood = Mood.NEUTRAL,
        is_question: bool = False
    ) -> ReactionChoice:
        """Select an appropriate reaction based on message context.
        
        Args:
            message_content: The message text
            sentiment: Sentiment score (-1.0 to 1.0)
            has_image: Whether message has an image
            has_link: Whether message has a link
            bot_mood: Current bot mood
            is_question: Whether message is a question
            
        Returns:
            ReactionChoice with emoji and reasoning
        """
        candidates = []
        
        # Content-based reactions
        content_lower = message_content.lower()
        
        # Detect funny content
        funny_keywords = ['哈哈', '笑', '草', 'lol', 'haha', '🤣', '😂']
        if any(kw in content_lower for kw in funny_keywords):
            candidates.extend([(emoji, "检测到搞笑内容") for emoji in self.funny_reactions])
        
        # Detect surprise/shock
        surprise_keywords = ['卧槽', '我去', '天啊', '牛逼', '厉害', '太强了', '！！', '？？']
        if any(kw in content_lower for kw in surprise_keywords):
            candidates.extend([(emoji, "检测到惊讶内容") for emoji in self.surprise_reactions])
        
        # Detect agreement/confirmation
        agreement_keywords = ['对', '是的', '没错', '确实', '同意', '支持']
        if any(kw in content_lower for kw in agreement_keywords):
            candidates.extend([(emoji, "检测到赞同内容") for emoji in self.agreement_reactions])
        
        # Questions get thinking emoji
        if is_question or '?' in message_content or '？' in message_content:
            candidates.extend([(emoji, "检测到问题") for emoji in self.confusion_reactions])
        
        # Image/link reactions
        if has_image:
            candidates.extend([(emoji, "有图片") for emoji in self.image_reactions])
        
        if has_link:
            candidates.extend([(emoji, "有链接") for emoji in self.link_reactions])
        
        # Sentiment-based reactions
        if sentiment > 0.5:
            candidates.extend([(emoji, "积极情绪") for emoji in self.positive_reactions])
        elif sentiment < -0.5:
            candidates.extend([(emoji, "消极情绪") for emoji in self.negative_reactions])
        else:
            candidates.extend([(emoji, "中性情绪") for emoji in self.neutral_reactions])
        
        # Mood-based reactions (higher weight)
        mood_emojis = self.mood_reactions.get(bot_mood, self.neutral_reactions)
        candidates.extend([(emoji, f"符合当前心情 {bot_mood.value}") for emoji in mood_emojis] * 2)
        
        # If no candidates, use neutral
        if not candidates:
            candidates = [(emoji, "默认反应") for emoji in self.neutral_reactions]
        
        # Select random candidate
        emoji, reasoning = random.choice(candidates)
        
        return ReactionChoice(emoji=emoji, reasoning=reasoning)
    
    def select_multiple_reactions(
        self,
        message_content: str,
        sentiment: float = 0.0,
        has_image: bool = False,
        has_link: bool = False,
        bot_mood: Mood = Mood.NEUTRAL,
        is_question: bool = False,
        count: int = 1
    ) -> list[ReactionChoice]:
        """Select multiple unique reactions.
        
        Args:
            message_content: The message text
            sentiment: Sentiment score
            has_image: Whether message has an image
            has_link: Whether message has a link
            bot_mood: Current bot mood
            is_question: Whether message is a question
            count: Number of reactions to select
            
        Returns:
            List of unique ReactionChoice objects
        """
        reactions = []
        used_emojis = set()
        
        for _ in range(count):
            # Try up to 10 times to get unique reaction
            for _ in range(10):
                reaction = self.select_reaction(
                    message_content=message_content,
                    sentiment=sentiment,
                    has_image=has_image,
                    has_link=has_link,
                    bot_mood=bot_mood,
                    is_question=is_question
                )
                
                if reaction.emoji not in used_emojis:
                    reactions.append(reaction)
                    used_emojis.add(reaction.emoji)
                    break
        
        return reactions
