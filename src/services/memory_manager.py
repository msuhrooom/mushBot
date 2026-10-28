"""Memory Manager - Manages short-term and long-term memories for users."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from enum import Enum
import logging

logger = logging.getLogger("memory_manager")


class MemoryType(Enum):
    """Memory type classification."""
    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"


class MemoryImportance(Enum):
    """Memory importance levels."""
    LOW = 1        # Casual chat
    MEDIUM = 2     # Interesting conversation
    HIGH = 3       # Important event or preference
    CRITICAL = 4   # Life event, key relationship info


@dataclass
class Memory:
    """Individual memory entry."""
    user_id: int
    content: str
    memory_type: MemoryType
    importance: int  # 1-4 (MemoryImportance)
    context: Dict[str, Any] = field(default_factory=dict)  # guild_id, channel_id, topic, etc.
    created_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None  # Only for STM
    
    def should_consolidate(self) -> bool:
        """Check if this STM should be promoted to LTM."""
        return (
            self.memory_type == MemoryType.SHORT_TERM 
            and self.importance >= MemoryImportance.HIGH.value
        )


@dataclass
class UserContext:
    """User context for recall."""
    user_id: int
    short_term_memories: List[Memory] = field(default_factory=list)
    long_term_memories: List[Memory] = field(default_factory=list)
    
    def get_summary(self) -> str:
        """Get a text summary of user memories."""
        summary_parts = []
        
        # LTM summary
        if self.long_term_memories:
            ltm_items = [m.content for m in self.long_term_memories[-5:]]  # Last 5
            summary_parts.append(f"长期记忆: {'; '.join(ltm_items)}")
        
        # STM summary
        if self.short_term_memories:
            stm_items = [m.content for m in self.short_term_memories[-3:]]  # Last 3
            summary_parts.append(f"最近聊过: {'; '.join(stm_items)}")
        
        return " | ".join(summary_parts) if summary_parts else "暂无记忆"


class MemoryManager:
    """Manages user memories with STM/LTM separation.
    
    Short-term memories (STM):
    - Stored in-memory and MongoDB
    - TTL: 2 hours
    - Used for current conversation context
    
    Long-term memories (LTM):
    - Stored in MongoDB
    - No TTL (persistent)
    - Important events, preferences, relationships
    """
    
    def __init__(self, mongo_manager=None):
        """Initialize memory manager.
        
        Args:
            mongo_manager: MongoDB manager instance for persistence
        """
        self.mongo = mongo_manager
        
        # In-memory cache for fast access
        self._stm_cache: Dict[int, List[Memory]] = {}  # user_id -> memories
        
        # Configuration
        self.STM_TTL_HOURS = 2  # Short-term memory expires after 2 hours
        self.MAX_STM_PER_USER = 20  # Max STM entries per user
        self.MAX_LTM_PER_USER = 50  # Max LTM entries per user
    
    async def record_interaction(
        self,
        user_id: int,
        content: str,
        importance: int = MemoryImportance.LOW.value,
        context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Record a new interaction to short-term memory.
        
        Args:
            user_id: Discord user ID
            content: Memory content
            importance: Importance level (1-4)
            context: Additional context (guild_id, channel_id, topic, etc.)
            
        Returns:
            True if recorded successfully
        """
        try:
            expires_at = datetime.utcnow() + timedelta(hours=self.STM_TTL_HOURS)
            
            memory = Memory(
                user_id=user_id,
                content=content,
                memory_type=MemoryType.SHORT_TERM,
                importance=importance,
                context=context or {},
                expires_at=expires_at
            )
            
            # Add to cache
            if user_id not in self._stm_cache:
                self._stm_cache[user_id] = []
            
            self._stm_cache[user_id].append(memory)
            
            # Limit cache size
            if len(self._stm_cache[user_id]) > self.MAX_STM_PER_USER:
                self._stm_cache[user_id] = self._stm_cache[user_id][-self.MAX_STM_PER_USER:]
            
            # Save to MongoDB
            if self.mongo and self.mongo.enabled:
                await self.mongo.save_memory(
                    user_id=user_id,
                    content=content,
                    memory_type=MemoryType.SHORT_TERM.value,
                    importance=importance,
                    context=context or {},
                    expires_at=expires_at
                )
            
            logger.debug(f"Recorded STM for user {user_id}: {content[:50]}...")
            return True
            
        except Exception as e:
            logger.error(f"Error recording interaction for user {user_id}: {e}")
            return False
    
    async def consolidate_memories(self, user_id: int) -> int:
        """Consolidate important STM to LTM.
        
        Args:
            user_id: Discord user ID
            
        Returns:
            Number of memories consolidated
        """
        try:
            consolidated_count = 0
            
            # Get STM from cache
            stm_list = self._stm_cache.get(user_id, [])
            
            for memory in stm_list:
                if memory.should_consolidate():
                    # Promote to LTM
                    await self._promote_to_ltm(memory)
                    consolidated_count += 1
            
            # Remove consolidated memories from cache
            self._stm_cache[user_id] = [
                m for m in stm_list if not m.should_consolidate()
            ]
            
            if consolidated_count > 0:
                logger.info(f"Consolidated {consolidated_count} memories to LTM for user {user_id}")
            
            return consolidated_count
            
        except Exception as e:
            logger.error(f"Error consolidating memories for user {user_id}: {e}")
            return 0
    
    async def _promote_to_ltm(self, memory: Memory) -> bool:
        """Promote a memory from STM to LTM.
        
        Args:
            memory: Memory to promote
            
        Returns:
            True if successful
        """
        try:
            if not self.mongo or not self.mongo.enabled:
                return False
            
            # Save as LTM (no expiration)
            await self.mongo.save_memory(
                user_id=memory.user_id,
                content=memory.content,
                memory_type=MemoryType.LONG_TERM.value,
                importance=memory.importance,
                context=memory.context,
                expires_at=None  # No expiration for LTM
            )
            
            logger.info(f"Promoted memory to LTM for user {memory.user_id}: {memory.content[:50]}...")
            return True
            
        except Exception as e:
            logger.error(f"Error promoting memory to LTM: {e}")
            return False
    
    async def recall_user_context(
        self,
        user_id: int,
        limit_stm: int = 5,
        limit_ltm: int = 5
    ) -> UserContext:
        """Recall user context for generating responses.
        
        Args:
            user_id: Discord user ID
            limit_stm: Max STM to retrieve
            limit_ltm: Max LTM to retrieve
            
        Returns:
            UserContext with relevant memories
        """
        try:
            context = UserContext(user_id=user_id)
            
            # Get STM from cache
            stm_list = self._stm_cache.get(user_id, [])
            context.short_term_memories = stm_list[-limit_stm:] if stm_list else []
            
            # Get LTM from MongoDB
            if self.mongo and self.mongo.enabled:
                ltm_docs = await self.mongo.get_memories(
                    user_id=user_id,
                    memory_type=MemoryType.LONG_TERM.value,
                    limit=limit_ltm
                )
                
                context.long_term_memories = [
                    Memory(
                        user_id=user_id,
                        content=doc['content'],
                        memory_type=MemoryType.LONG_TERM,
                        importance=doc['importance'],
                        context=doc.get('context', {}),
                        created_at=doc['created_at']
                    )
                    for doc in ltm_docs
                ]
            
            logger.debug(
                f"Recalled context for user {user_id}: "
                f"{len(context.short_term_memories)} STM, {len(context.long_term_memories)} LTM"
            )
            
            return context
            
        except Exception as e:
            logger.error(f"Error recalling user context for user {user_id}: {e}")
            return UserContext(user_id=user_id)
    
    async def get_user_summary(self, user_id: int) -> str:
        """Get a text summary of user's memories.
        
        Args:
            user_id: Discord user ID
            
        Returns:
            Summary string
        """
        context = await self.recall_user_context(user_id)
        return context.get_summary()
    
    async def cleanup_expired_stm(self) -> int:
        """Clean up expired STM from cache.
        
        Returns:
            Number of memories cleaned up
        """
        try:
            now = datetime.utcnow()
            cleaned_count = 0
            
            for user_id, memories in list(self._stm_cache.items()):
                original_count = len(memories)
                
                # Filter out expired memories
                self._stm_cache[user_id] = [
                    m for m in memories
                    if m.expires_at and m.expires_at > now
                ]
                
                cleaned = original_count - len(self._stm_cache[user_id])
                cleaned_count += cleaned
                
                # Remove empty entries
                if not self._stm_cache[user_id]:
                    del self._stm_cache[user_id]
            
            if cleaned_count > 0:
                logger.info(f"Cleaned up {cleaned_count} expired STM entries")
            
            return cleaned_count
            
        except Exception as e:
            logger.error(f"Error cleaning up expired STM: {e}")
            return 0


# Global instance (will be initialized with MongoDB manager)
_memory_manager: Optional[MemoryManager] = None


def get_memory_manager(mongo_manager=None) -> MemoryManager:
    """Get or create the global memory manager instance.
    
    Args:
        mongo_manager: MongoDB manager instance
        
    Returns:
        MemoryManager instance
    """
    global _memory_manager
    if _memory_manager is None:
        _memory_manager = MemoryManager(mongo_manager=mongo_manager)
        logger.info("Memory Manager initialized")
    return _memory_manager
