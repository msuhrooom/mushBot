"""Mood Manager - Tracks and updates bot's emotional state."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Dict, Optional
import asyncio
import logging
import time

logger = logging.getLogger("mood_manager")


class Mood(Enum):
    """Bot mood states."""
    NEUTRAL = "neutral"      # Default calm state
    HAPPY = "happy"          # Positive interactions
    EXCITED = "excited"      # Very positive/energetic
    TIRED = "tired"          # Been talked to too much
    ANNOYED = "annoyed"      # Negative interactions
    SHY = "shy"              # After being complimented


@dataclass
class MoodState:
    """Complete mood state for a guild/channel."""
    current_mood: Mood = Mood.NEUTRAL
    mood_value: float = 0.0  # -100 to +100 (negative = bad, positive = good)
    energy: float = 100.0    # 0 to 100 (how much stamina)
    last_update: float = field(default_factory=time.time)
    interaction_count: int = 0  # Interactions in last hour
    last_interaction_time: float = 0.0
    
    def get_mood_description(self) -> str:
        """Get a text description of the mood."""
        descriptions = {
            Mood.NEUTRAL: "平静",
            Mood.HAPPY: "开心", 
            Mood.EXCITED: "兴奋",
            Mood.TIRED: "累了",
            Mood.ANNOYED: "不爽",
            Mood.SHY: "害羞"
        }
        return descriptions.get(self.current_mood, "平静")
    
    def get_mood_emoji(self) -> str:
        """Get an emoji representing the mood."""
        emojis = {
            Mood.NEUTRAL: "😐",
            Mood.HAPPY: "😊",
            Mood.EXCITED: "🤩",
            Mood.TIRED: "😴",
            Mood.ANNOYED: "😒",
            Mood.SHY: "😳"
        }
        return emojis.get(self.current_mood, "😐")


class MoodManager:
    """Manages bot's emotional state across different guilds/channels.
    
    The mood system simulates human-like emotional responses:
    - Positive interactions → Happy/Excited
    - Too many interactions → Tired
    - Negative interactions → Annoyed
    - Compliments → Shy
    - Energy decays over time
    - Mood returns to neutral naturally
    """
    
    def __init__(self):
        self.guild_moods: Dict[int, MoodState] = {}
        self._decay_task: Optional[asyncio.Task] = None
        
        # Configuration
        self.DECAY_INTERVAL = 60  # Update moods every 60 seconds
        self.MOOD_DECAY_RATE = 5.0  # Points per minute toward neutral
        self.ENERGY_RECOVERY_RATE = 5.0  # Energy recovery per minute (increased from 2.0)
        self.ENERGY_COST_PER_MESSAGE = 3.0  # Energy cost per bot message
        
        # Mood thresholds
        self.HAPPY_THRESHOLD = 20.0
        self.EXCITED_THRESHOLD = 50.0
        self.ANNOYED_THRESHOLD = -45.0
        self.TIRED_ENERGY = 30.0
    
    async def start(self):
        """Start the mood decay background task."""
        if self._decay_task is None or self._decay_task.done():
            self._decay_task = asyncio.create_task(self._decay_loop())
            logger.info("Mood Manager started")
    
    async def stop(self):
        """Stop the mood decay background task."""
        if self._decay_task and not self._decay_task.done():
            self._decay_task.cancel()
            try:
                await self._decay_task
            except asyncio.CancelledError:
                pass
            logger.info("Mood Manager stopped")
    
    def get_mood_state(self, guild_id: int) -> MoodState:
        """Get the mood state for a guild.
        
        Args:
            guild_id: Discord guild ID
            
        Returns:
            MoodState for that guild
        """
        if guild_id not in self.guild_moods:
            self.guild_moods[guild_id] = MoodState()
        return self.guild_moods[guild_id]
    
    def update_mood(
        self,
        guild_id: int,
        sentiment: float,
        is_compliment: bool = False,
        is_mention: bool = False,
        message_length: int = 0
    ):
        """Update mood based on an interaction.
        
        Args:
            guild_id: Discord guild ID
            sentiment: Sentiment value (-1.0 to 1.0, or any float)
            is_compliment: Whether the message was a compliment
            is_mention: Whether bot was mentioned
            message_length: Length of the message
        """
        state = self.get_mood_state(guild_id)
        
        # Update interaction tracking
        state.interaction_count += 1
        state.last_interaction_time = time.time()
        
        # Apply sentiment to mood value. Negative changes are capped so light
        # disagreement does not quickly become an annoyed persona.
        mood_change = self._mood_change_from_sentiment(sentiment)
        
        # Bonus for compliments
        if is_compliment:
            mood_change += 15.0
            state.current_mood = Mood.SHY
            logger.debug(f"Guild {guild_id}: Compliment detected → Shy")
        
        # Apply mood change
        state.mood_value += mood_change
        state.mood_value = max(-100.0, min(100.0, state.mood_value))  # Clamp
        
        # Cost energy for interaction
        if is_mention:
            state.energy -= self.ENERGY_COST_PER_MESSAGE
        
        # Recover some energy naturally
        time_since_last = time.time() - state.last_update
        energy_recovery = (time_since_last / 60.0) * self.ENERGY_RECOVERY_RATE
        state.energy = min(100.0, state.energy + energy_recovery)
        
        # Determine mood from value and energy
        state.current_mood = self._determine_mood(state)
        
        state.last_update = time.time()
        
        logger.debug(
            f"Guild {guild_id}: Mood={state.current_mood.value} "
            f"(value={state.mood_value:.1f}, energy={state.energy:.1f})"
        )
    
    def _determine_mood(self, state: MoodState) -> Mood:
        """Determine mood from current state.
        
        Args:
            state: Current mood state
            
        Returns:
            Appropriate Mood enum
        """
        # Energy-based moods take precedence
        if state.energy < self.TIRED_ENERGY:
            return Mood.TIRED
        
        # Value-based moods
        if state.mood_value >= self.EXCITED_THRESHOLD:
            return Mood.EXCITED
        elif state.mood_value >= self.HAPPY_THRESHOLD:
            return Mood.HAPPY
        elif state.mood_value <= self.ANNOYED_THRESHOLD:
            return Mood.ANNOYED
        else:
            return Mood.NEUTRAL
    
    def apply_bot_reply_cost(self, guild_id: int, cost: float = None):
        """Apply energy cost when bot sends a message or reacts.
        
        Args:
            guild_id: Discord guild ID
            cost: Energy cost (defaults to ENERGY_COST_PER_MESSAGE)
        """
        if cost is None:
            cost = self.ENERGY_COST_PER_MESSAGE
        
        state = self.get_mood_state(guild_id)
        state.energy -= cost
        state.energy = max(0.0, state.energy)
        
        # Check if bot is now tired
        if state.energy < self.TIRED_ENERGY and state.current_mood != Mood.TIRED:
            state.current_mood = Mood.TIRED
            logger.info(f"Guild {guild_id}: Bot is now tired (energy={state.energy:.1f})")
    
    async def _decay_loop(self):
        """Background task to decay moods toward neutral."""
        while True:
            try:
                await asyncio.sleep(self.DECAY_INTERVAL)
                self._apply_decay()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in mood decay loop: {e}")
    
    def _apply_decay(self):
        """Apply mood decay to all guilds."""
        now = time.time()
        
        for guild_id, state in self.guild_moods.items():
            time_since_update = now - state.last_update
            minutes_elapsed = time_since_update / 60.0
            
            # Decay mood value toward 0 (neutral)
            decay_amount = self.MOOD_DECAY_RATE * minutes_elapsed
            if state.mood_value > 0:
                state.mood_value = max(0.0, state.mood_value - decay_amount)
            elif state.mood_value < 0:
                state.mood_value = min(0.0, state.mood_value + decay_amount)
            
            # Recover energy naturally
            energy_recovery = self.ENERGY_RECOVERY_RATE * minutes_elapsed
            state.energy = min(100.0, state.energy + energy_recovery)
            
            # Update mood based on new values
            old_mood = state.current_mood
            state.current_mood = self._determine_mood(state)
            
            # Log mood changes
            if old_mood != state.current_mood:
                logger.info(
                    f"Guild {guild_id}: Mood changed {old_mood.value} → {state.current_mood.value}"
                )
            
            state.last_update = now
    
    def get_mood_influence_on_reply(self, guild_id: int) -> str:
        """Get mood-based instructions to add to prompts.
        
        Args:
            guild_id: Discord guild ID
            
        Returns:
            Mood influence string for prompt
        """
        state = self.get_mood_state(guild_id)
        
        influences = {
            Mood.NEUTRAL: "保持平常心态回复。",
            Mood.HAPPY: "心情不错，可以更友善、更愿意聊天。",
            Mood.EXCITED: "很兴奋！回复可以更热情、更活跃。",
            Mood.TIRED: "有点累，回复简短一点就好。",
            Mood.ANNOYED: "有点不耐烦，但仍然友好。可以简短吐槽，不能拒绝对方或阴阳怪气。",
            Mood.SHY: "有点害羞，回复可以带点扰捏、卖萃。"
        }
        
        return influences.get(state.current_mood, influences[Mood.NEUTRAL])

    @staticmethod
    def _mood_change_from_sentiment(sentiment: float) -> float:
        if sentiment >= 0:
            return min(10.0, sentiment * 10.0)
        if sentiment <= -0.8:
            return max(-12.0, sentiment * 12.0)
        return max(-5.0, sentiment * 8.0)
    
    def analyze_message_sentiment(self, content: str) -> float:
        """Simple sentiment analysis of message content.
        
        Args:
            content: Message text
            
        Returns:
            Sentiment score (-1.0 to 1.0)
        """
        # Positive keywords
        positive_words = [
            '好', '棒', '赞', '喜欢', '爱', '开心', '哈哈', '笑', 
            '厉害', '牛', '强', '可爱', '萌', '棒棒', '太好了',
            '！！', '233', 'www', 'hhh'
        ]
        
        light_negative_words = ['无聊', '没意思', '烦', '吵']
        strong_negative_words = ['滚', '闭嘴', '垃圾', '傻', '蠢', '讨厌', '烂', '笨']
        mild_negative_words = ['坏', '差']
        
        content_lower = content.lower()
        
        positive_count = sum(1 for word in positive_words if word in content_lower)
        light_negative_count = sum(1 for word in light_negative_words if word in content_lower)
        strong_negative_count = sum(1 for word in strong_negative_words if word in content_lower)
        mild_negative_count = sum(1 for word in mild_negative_words if word in content_lower)
        negative_count = light_negative_count + strong_negative_count + mild_negative_count
        
        # Simple scoring
        if positive_count > negative_count:
            return min(1.0, positive_count * 0.3)
        elif strong_negative_count > 0:
            return max(-1.0, -(strong_negative_count * 0.5 + light_negative_count * 0.15))
        elif negative_count > positive_count:
            return max(-0.5, -(light_negative_count * 0.15 + mild_negative_count * 0.2))
        else:
            return 0.0


# Global instance
mood_manager = MoodManager()
"""Global mood manager instance"""
