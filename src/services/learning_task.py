"""Background learning task for user profiling and memory consolidation."""

import logging
from manager.async_task_manager import AsyncTask
from services.memory_manager import get_memory_manager
from services.user_profiler import get_user_profiler

logger = logging.getLogger("learning_task")


class UserLearningTask(AsyncTask):
    """Background task that learns user profiles and consolidates memories.
    
    This task runs periodically to:
    1. Update user profiles based on recent interactions
    2. Consolidate important short-term memories to long-term
    3. Clean up expired short-term memories
    
    All learning happens silently in the background with console logging only.
    """
    
    def __init__(self, memory_manager=None, user_profiler=None):
        """Initialize learning task.
        
        Args:
            memory_manager: MemoryManager instance
            user_profiler: UserProfiler instance
        """
        super().__init__(
            task_name="UserLearningTask",
            wait_before_start=60,  # Wait 1 minute before first run
            run_interval=1800  # Run every 30 minutes
        )
        
        self.memory_manager = memory_manager
        self.user_profiler = user_profiler
    
    async def run(self):
        """Execute learning pipeline."""
        try:
            logger.info("[LEARNING] Starting learning cycle...")
            
            # Get all active users (those with buffered interactions)
            if not self.user_profiler:
                logger.warning("[LEARNING] User profiler not initialized, skipping")
                return
            
            active_users = await self.user_profiler.get_all_active_users()
            
            if not active_users:
                logger.info("[LEARNING] No active users to learn from")
                return
            
            logger.info(f"[LEARNING] Processing {len(active_users)} active users")
            
            # Process each user
            profiles_updated = 0
            memories_consolidated = 0
            
            for user_id in active_users:
                try:
                    # Step 1: Update user profile
                    profile = await self.user_profiler.learn_user_profile(user_id)
                    
                    if profile:
                        profiles_updated += 1
                        
                        # Log what we learned
                        interests_str = ", ".join(profile.interests[:3]) if profile.interests else "none"
                        traits = profile.personality_traits
                        
                        logger.info(
                            f"[LEARNING] User {user_id}: "
                            f"style={profile.interaction_style}, "
                            f"relationship={profile.relationship_level}, "
                            f"interests=[{interests_str}], "
                            f"extrovert={traits.get('extrovert', 0):.2f}, "
                            f"humor={traits.get('humor', 0):.2f}"
                        )
                    
                    # Step 2: Consolidate memories (if memory manager available)
                    if self.memory_manager:
                        consolidated = await self.memory_manager.consolidate_memories(user_id)
                        if consolidated > 0:
                            memories_consolidated += consolidated
                            logger.info(f"[LEARNING] Consolidated {consolidated} memories for user {user_id}")
                
                except Exception as e:
                    logger.error(f"[LEARNING] Error processing user {user_id}: {e}")
            
            # Step 3: Clean up expired STM
            if self.memory_manager:
                cleaned = await self.memory_manager.cleanup_expired_stm()
                if cleaned > 0:
                    logger.info(f"[LEARNING] Cleaned up {cleaned} expired short-term memories")
            
            # Summary
            logger.info(
                f"[LEARNING] Cycle complete: "
                f"{profiles_updated} profiles updated, "
                f"{memories_consolidated} memories consolidated"
            )
            
        except Exception as e:
            logger.error(f"[LEARNING] Error in learning cycle: {e}", exc_info=True)
