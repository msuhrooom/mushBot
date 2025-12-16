"""User Profiler - Automatically learns and profiles user personalities."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Any
from collections import defaultdict, Counter
import logging

logger = logging.getLogger("user_profiler")


@dataclass
class UserProfile:
    """User personality profile."""
    user_id: int
    
    # Personality traits
    personality_traits: Dict[str, float] = field(default_factory=dict)  # trait_name -> score (0-1)
    
    # Interests
    interests: List[str] = field(default_factory=list)  # Topics user is interested in
    topic_frequencies: Dict[str, int] = field(default_factory=dict)  # topic -> count
    
    # Interaction style
    interaction_style: str = "unknown"  # casual, formal, playful
    avg_message_length: float = 0.0
    emoji_usage: float = 0.0  # How often user uses emojis
    
    # Relationship level
    relationship_level: str = "stranger"  # stranger, acquaintance, friend, close_friend
    interaction_count: int = 0
    
    # Activity pattern
    activity_pattern: Dict[str, Any] = field(default_factory=dict)
    last_interaction: Optional[datetime] = None
    
    # Learning metadata
    last_learned: Optional[datetime] = None
    confidence: float = 0.0  # How confident we are in this profile (0-1)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert profile to dict for MongoDB storage."""
        return {
            "personality_traits": self.personality_traits,
            "interests": self.interests,
            "topic_frequencies": self.topic_frequencies,
            "interaction_style": self.interaction_style,
            "avg_message_length": self.avg_message_length,
            "emoji_usage": self.emoji_usage,
            "relationship_level": self.relationship_level,
            "interaction_count": self.interaction_count,
            "activity_pattern": self.activity_pattern,
            "last_interaction": self.last_interaction,
            "last_learned": self.last_learned,
            "confidence": self.confidence
        }
    
    @classmethod
    def from_dict(cls, user_id: int, data: Dict[str, Any]) -> 'UserProfile':
        """Create profile from dict."""
        profile = cls(user_id=user_id)
        profile.personality_traits = data.get("personality_traits", {})
        profile.interests = data.get("interests", [])
        profile.topic_frequencies = data.get("topic_frequencies", {})
        profile.interaction_style = data.get("interaction_style", "unknown")
        profile.avg_message_length = data.get("avg_message_length", 0.0)
        profile.emoji_usage = data.get("emoji_usage", 0.0)
        profile.relationship_level = data.get("relationship_level", "stranger")
        profile.interaction_count = data.get("interaction_count", 0)
        profile.activity_pattern = data.get("activity_pattern", {})
        profile.last_interaction = data.get("last_interaction")
        profile.last_learned = data.get("last_learned")
        profile.confidence = data.get("confidence", 0.0)
        return profile


class UserProfiler:
    """Automatically learns and profiles user personalities.
    
    Analyzes:
    - Message patterns (length, frequency, timing)
    - Topic preferences (keywords, interests)
    - Interaction style (formal/casual/playful)
    - Relationship level (based on interaction frequency)
    - Personality traits (extrovert/introvert, humor, etc.)
    """
    
    def __init__(self, mongo_manager=None):
        """Initialize user profiler.
        
        Args:
            mongo_manager: MongoDB manager for persistence
        """
        self.mongo = mongo_manager
        
        # In-memory cache for fast access
        self._profile_cache: Dict[int, UserProfile] = {}
        
        # Learning data buffer (user_id -> list of interaction data)
        self._learning_buffer: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        
        # Configuration
        self.MIN_INTERACTIONS_FOR_PROFILE = 10  # Need at least 10 interactions
        self.BUFFER_SIZE = 50  # Keep last 50 interactions for learning
    
    async def record_interaction(
        self,
        user_id: int,
        message_content: str,
        guild_id: int,
        has_emoji: bool = False,
        has_image: bool = False,
        sentiment: float = 0.0
    ):
        """Record a user interaction for learning.
        
        Args:
            user_id: Discord user ID
            message_content: Message content
            guild_id: Guild ID
            has_emoji: Whether message contains emojis
            has_image: Whether message contains images
            sentiment: Sentiment score (-1 to 1)
        """
        try:
            # Add to learning buffer
            interaction_data = {
                "content": message_content,
                "guild_id": guild_id,
                "length": len(message_content),
                "has_emoji": has_emoji,
                "has_image": has_image,
                "sentiment": sentiment,
                "timestamp": datetime.utcnow()
            }
            
            self._learning_buffer[user_id].append(interaction_data)
            
            # Limit buffer size
            if len(self._learning_buffer[user_id]) > self.BUFFER_SIZE:
                self._learning_buffer[user_id] = self._learning_buffer[user_id][-self.BUFFER_SIZE:]
            
            logger.debug(f"Recorded interaction for user {user_id}")
            
        except Exception as e:
            logger.error(f"Error recording interaction for user {user_id}: {e}")
    
    async def learn_user_profile(self, user_id: int) -> Optional[UserProfile]:
        """Learn/update user profile from interaction buffer.
        
        Args:
            user_id: Discord user ID
            
        Returns:
            Updated UserProfile or None if not enough data
        """
        try:
            interactions = self._learning_buffer.get(user_id, [])
            
            if len(interactions) < self.MIN_INTERACTIONS_FOR_PROFILE:
                logger.debug(f"Not enough interactions for user {user_id} ({len(interactions)} < {self.MIN_INTERACTIONS_FOR_PROFILE})")
                return None
            
            # Get or create profile
            profile = self._profile_cache.get(user_id)
            if not profile:
                # Try loading from MongoDB
                profile = await self._load_profile_from_db(user_id)
                if not profile:
                    profile = UserProfile(user_id=user_id)
            
            # Analyze interactions
            self._analyze_message_patterns(profile, interactions)
            self._analyze_topics(profile, interactions)
            self._analyze_interaction_style(profile, interactions)
            self._analyze_personality_traits(profile, interactions)
            self._update_relationship_level(profile, interactions)
            
            # Update metadata
            profile.last_learned = datetime.utcnow()
            profile.last_interaction = interactions[-1]["timestamp"] if interactions else None
            profile.interaction_count = len(interactions)
            profile.confidence = min(1.0, len(interactions) / 100.0)  # Max confidence at 100 interactions
            
            # Cache profile
            self._profile_cache[user_id] = profile
            
            # Save to MongoDB
            if self.mongo and self.mongo.enabled:
                await self._save_profile_to_db(profile)
            
            logger.info(f"[LEARNING] Updated profile for user {user_id}: {profile.interaction_style}, {profile.relationship_level}, confidence={profile.confidence:.2f}")
            
            return profile
            
        except Exception as e:
            logger.error(f"Error learning user profile for user {user_id}: {e}")
            return None
    
    def _analyze_message_patterns(self, profile: UserProfile, interactions: List[Dict[str, Any]]):
        """Analyze message length and patterns."""
        lengths = [i["length"] for i in interactions]
        profile.avg_message_length = sum(lengths) / len(lengths) if lengths else 0.0
        
        emoji_count = sum(1 for i in interactions if i.get("has_emoji", False))
        profile.emoji_usage = emoji_count / len(interactions) if interactions else 0.0
    
    def _analyze_topics(self, profile: UserProfile, interactions: List[Dict[str, Any]]):
        """Analyze topic preferences from message content."""
        # Keywords for common topics
        topic_keywords = {
            "游戏": ["游戏", "玩", "打", "rank", "段位", "皮肤", "技能"],
            "音乐": ["音乐", "歌", "唱", "听", "旋律", "节奏"],
            "舞萌": ["舞萌", "maimai", "mai", "dx", "谱面"],
            "日常": ["今天", "昨天", "刚刚", "最近"],
            "技术": ["代码", "编程", "bug", "debug", "开发"],
            "美食": ["吃", "饭", "菜", "好吃", "餐厅"],
            "动漫": ["动漫", "番", "漫画", "二次元"]
        }
        
        topic_counter = Counter()
        
        for interaction in interactions:
            content = interaction["content"].lower()
            for topic, keywords in topic_keywords.items():
                if any(kw in content for kw in keywords):
                    topic_counter[topic] += 1
        
        # Update profile
        profile.topic_frequencies = dict(topic_counter)
        profile.interests = [topic for topic, count in topic_counter.most_common(5)]
    
    def _analyze_interaction_style(self, profile: UserProfile, interactions: List[Dict[str, Any]]):
        """Determine interaction style (casual, formal, playful)."""
        # Heuristics
        avg_length = profile.avg_message_length
        emoji_usage = profile.emoji_usage
        
        # Check for casual markers
        casual_markers = ["哈哈", "哦", "呀", "啊", "嘛", "吧", "！", "？", "www", "233"]
        casual_count = sum(
            1 for i in interactions
            if any(marker in i["content"] for marker in casual_markers)
        )
        casual_ratio = casual_count / len(interactions) if interactions else 0.0
        
        # Classify
        if emoji_usage > 0.3 or casual_ratio > 0.5:
            profile.interaction_style = "playful"
        elif avg_length > 50:
            profile.interaction_style = "formal"
        else:
            profile.interaction_style = "casual"
    
    def _analyze_personality_traits(self, profile: UserProfile, interactions: List[Dict[str, Any]]):
        """Analyze personality traits from interactions."""
        # Initialize traits if empty
        if not profile.personality_traits:
            profile.personality_traits = {
                "extrovert": 0.5,  # 0 = introvert, 1 = extrovert
                "humor": 0.5,      # 0 = serious, 1 = humorous
                "positive": 0.5,   # 0 = negative, 1 = positive
            }
        
        # Extrovert: longer messages, more emojis, higher frequency
        extrovert_score = 0.0
        if profile.avg_message_length > 30:
            extrovert_score += 0.3
        if profile.emoji_usage > 0.2:
            extrovert_score += 0.3
        if len(interactions) > 20:
            extrovert_score += 0.4
        profile.personality_traits["extrovert"] = min(1.0, extrovert_score)
        
        # Humor: playful words, emojis
        humor_indicators = ["哈哈", "笑", "好笑", "搞笑", "有趣", "www", "233", "草"]
        humor_count = sum(
            1 for i in interactions
            if any(ind in i["content"] for ind in humor_indicators)
        )
        profile.personality_traits["humor"] = min(1.0, humor_count / len(interactions) * 3)
        
        # Positive: sentiment analysis
        sentiments = [i.get("sentiment", 0.0) for i in interactions]
        avg_sentiment = sum(sentiments) / len(sentiments) if sentiments else 0.0
        profile.personality_traits["positive"] = (avg_sentiment + 1.0) / 2.0  # Map -1~1 to 0~1
    
    def _update_relationship_level(self, profile: UserProfile, interactions: List[Dict[str, Any]]):
        """Update relationship level based on interaction frequency."""
        interaction_count = len(interactions)
        
        if interaction_count < 10:
            profile.relationship_level = "stranger"
        elif interaction_count < 30:
            profile.relationship_level = "acquaintance"
        elif interaction_count < 100:
            profile.relationship_level = "friend"
        else:
            profile.relationship_level = "close_friend"
    
    async def get_profile(self, user_id: int) -> Optional[UserProfile]:
        """Get user profile.
        
        Args:
            user_id: Discord user ID
            
        Returns:
            UserProfile or None if not found
        """
        # Check cache first
        if user_id in self._profile_cache:
            return self._profile_cache[user_id]
        
        # Load from MongoDB
        profile = await self._load_profile_from_db(user_id)
        if profile:
            self._profile_cache[user_id] = profile
        
        return profile
    
    async def _load_profile_from_db(self, user_id: int) -> Optional[UserProfile]:
        """Load profile from MongoDB."""
        if not self.mongo or not self.mongo.enabled:
            return None
        
        try:
            prefs = await self.mongo.get_user_preference(user_id)
            if prefs and "profile" in prefs:
                profile = UserProfile.from_dict(user_id, prefs["profile"])
                logger.debug(f"Loaded profile for user {user_id} from MongoDB")
                return profile
        except Exception as e:
            logger.error(f"Error loading profile from MongoDB for user {user_id}: {e}")
        
        return None
    
    async def _save_profile_to_db(self, profile: UserProfile):
        """Save profile to MongoDB."""
        if not self.mongo or not self.mongo.enabled:
            return
        
        try:
            await self.mongo.update_user_preference(
                user_id=profile.user_id,
                preferences={"profile": profile.to_dict()}
            )
            logger.debug(f"Saved profile for user {profile.user_id} to MongoDB")
        except Exception as e:
            logger.error(f"Error saving profile to MongoDB for user {profile.user_id}: {e}")
    
    async def get_all_active_users(self) -> List[int]:
        """Get all users with buffered interactions.
        
        Returns:
            List of user IDs
        """
        return list(self._learning_buffer.keys())


# Global instance
_user_profiler: Optional[UserProfiler] = None


def get_user_profiler(mongo_manager=None) -> UserProfiler:
    """Get or create the global user profiler instance.
    
    Args:
        mongo_manager: MongoDB manager instance
        
    Returns:
        UserProfiler instance
    """
    global _user_profiler
    if _user_profiler is None:
        _user_profiler = UserProfiler(mongo_manager=mongo_manager)
        logger.info("User Profiler initialized")
    return _user_profiler
