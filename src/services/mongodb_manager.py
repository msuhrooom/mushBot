"""MongoDB manager for persistent storage with TTL support."""

import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
import logging

try:
    from motor.motor_asyncio import AsyncIOMotorClient
    from pymongo import ASCENDING
    MONGODB_AVAILABLE = True
except ImportError:
    MONGODB_AVAILABLE = False
    logging.warning("pymongo/motor not installed. MongoDB features will be disabled.")


class MongoDBManager:
    def __init__(self, uri: Optional[str] = None):
        """Initialize MongoDB connection.
        
        Args:
            uri: MongoDB connection URI. If None, reads from MONGODB_URI env var.
        """
        self.uri = uri or os.getenv("MONGODB_URI")
        self.client: Optional[AsyncIOMotorClient] = None
        self.db = None
        self.enabled = False
        
        if not MONGODB_AVAILABLE:
            logging.warning("MongoDB libraries not available. Using fallback mode.")
            return
        
        if not self.uri:
            logging.warning("MONGODB_URI not set. MongoDB features disabled.")
            return
        
        try:
            self.client = AsyncIOMotorClient(self.uri)
            self.db = self.client.mushbot
            self.enabled = True
            logging.info("MongoDB connection initialized successfully")
        except Exception as e:
            logging.error(f"Failed to connect to MongoDB: {e}")
            self.enabled = False
    
    async def setup_indexes(self):
        """Create TTL indexes and other necessary indexes."""
        if not self.enabled:
            return
        
        try:
            # Sessions: expire after 7 days
            await self.db.sessions.create_index(
                "expires_at",
                expireAfterSeconds=0
            )
            
            # Message history: expire after 24 hours
            await self.db.message_history.create_index(
                "expires_at",
                expireAfterSeconds=0
            )
            await self.db.message_history.create_index([
                ("guild_id", ASCENDING),
                ("timestamp", ASCENDING)
            ])
            
            # Feedback: expire after 30 days
            await self.db.feedback.create_index(
                "expires_at",
                expireAfterSeconds=0
            )
            await self.db.feedback.create_index("guild_id")
            
            # Guild stats: indexed by guild_id
            await self.db.guild_stats.create_index("guild_id", unique=True)
            
            # User preferences: indexed by user_id
            await self.db.user_preferences.create_index("user_id", unique=True)
            
            # Game knowledge: compound indexes for per-server queries
            await self.db.game_knowledge.create_index([
                ("guild_id", ASCENDING),
                ("keyword", ASCENDING)
            ])
            await self.db.game_knowledge.create_index([
                ("guild_id", ASCENDING),
                ("game_type", ASCENDING)
            ])
            await self.db.game_knowledge.create_index("is_global")
            await self.db.game_knowledge.create_index("keyword")  # For global search
            await self.db.game_knowledge.create_index(
                "learned_at",
                expireAfterSeconds=2592000  # 30 days
            )
            
            # User memories: indexed by user_id and memory_type, with TTL for STM
            await self.db.user_memories.create_index([
                ("user_id", ASCENDING),
                ("memory_type", ASCENDING)
            ])
            await self.db.user_memories.create_index(
                "expires_at",
                expireAfterSeconds=0  # TTL for short-term memories
            )
            await self.db.user_memories.create_index("created_at")
            
            # Internet slang: compound indexes for per-server queries
            await self.db.internet_slang.create_index([
                ("guild_id", ASCENDING),
                ("keyword", ASCENDING)
            ])
            await self.db.internet_slang.create_index("is_global")
            await self.db.internet_slang.create_index("keyword")  # For global search
            await self.db.internet_slang.create_index(
                "learned_at",
                expireAfterSeconds=7776000  # 90 days
            )
            await self.db.internet_slang.create_index("use_count")
            
            logging.info("MongoDB indexes created successfully")
        except Exception as e:
            logging.error(f"Failed to create MongoDB indexes: {e}")
    
    # ===== Session Management =====
    
    async def get_session(self, session_id: int) -> Dict[str, Any]:
        """Get session data by ID (user_id or guild_id).
        
        Args:
            session_id: User ID or guild ID
            
        Returns:
            Session dict with 'messages' list, or empty dict with empty messages
        """
        if not self.enabled:
            return {"messages": []}
        
        try:
            session = await self.db.sessions.find_one({"_id": str(session_id)})
            if session:
                logging.info(f"Session retrieved from MongoDB - ID: {session_id}, Messages: {len(session.get('messages', []))}")
                return {"messages": session.get("messages", [])}
            logging.info(f"No session found in MongoDB for ID: {session_id}")
            return {"messages": []}
        except Exception as e:
            logging.error(f"Error getting session {session_id}: {e}")
            return {"messages": []}
    
    async def save_session(self, session_id: int, session: Dict[str, Any]) -> bool:
        """Save or update session data.
        
        Args:
            session_id: User ID or guild ID
            session: Session dict with messages
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            expires_at = now + timedelta(days=7)
            
            result = await self.db.sessions.update_one(
                {"_id": str(session_id)},
                {
                    "$set": {
                        "messages": session.get("messages", []),
                        "updated_at": now,
                        "expires_at": expires_at
                    },
                    "$setOnInsert": {
                        "created_at": now
                    }
                },
                upsert=True
            )
            logging.info(f"Session saved to MongoDB - ID: {session_id}, Messages: {len(session.get('messages', []))}, Modified: {result.modified_count}, Upserted: {result.upserted_id is not None}")
            return True
        except Exception as e:
            logging.error(f"Error saving session {session_id}: {e}")
            return False
    
    # ===== Message History =====
    
    async def record_message(
        self,
        guild_id: int,
        user_id: int,
        content: str,
        has_image: bool = False,
        has_link: bool = False,
        message_id: Optional[int] = None
    ) -> bool:
        """Record a message to history.
        
        Args:
            guild_id: Discord guild ID
            user_id: Discord user ID
            content: Message content
            has_image: Whether message has image attachments
            has_link: Whether message contains links
            message_id: Discord message ID
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            expires_at = now + timedelta(hours=24)
            
            doc = {
                "guild_id": str(guild_id),
                "user_id": str(user_id),
                "content": content,
                "has_image": has_image,
                "has_link": has_link,
                "timestamp": now,
                "expires_at": expires_at
            }
            
            if message_id:
                doc["message_id"] = str(message_id)
            
            result = await self.db.message_history.insert_one(doc)
            logging.info(f"Message recorded to MongoDB - Guild: {guild_id}, User: {user_id}, ID: {result.inserted_id}")
            return True
        except Exception as e:
            logging.error(f"Error recording message: {e}")
            return False
    
    async def get_recent_messages(
        self,
        guild_id: int,
        minutes: int = 5,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Get recent messages from a guild.
        
        Args:
            guild_id: Discord guild ID
            minutes: How many minutes back to fetch
            limit: Maximum number of messages
            
        Returns:
            List of message documents
        """
        if not self.enabled:
            return []
        
        try:
            cutoff = datetime.utcnow() - timedelta(minutes=minutes)
            cursor = self.db.message_history.find({
                "guild_id": str(guild_id),
                "timestamp": {"$gte": cutoff}
            }).sort("timestamp", ASCENDING).limit(limit)
            
            messages = await cursor.to_list(length=limit)
            return messages
        except Exception as e:
            logging.error(f"Error getting recent messages: {e}")
            return []
    
    # ===== Feedback Collection =====
    
    async def record_feedback(
        self,
        message_id: int,
        guild_id: int,
        bot_reply: str,
        user_reaction: str,
        context: Optional[str] = None
    ) -> bool:
        """Record user feedback on bot's reply.
        
        Args:
            message_id: Discord message ID of bot's reply
            guild_id: Discord guild ID
            bot_reply: Bot's reply content
            user_reaction: Type of reaction (thumbs_up, reply, ignore, etc.)
            context: Context that triggered the bot reply
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            expires_at = now + timedelta(days=30)
            
            result = await self.db.feedback.insert_one({
                "message_id": str(message_id),
                "guild_id": str(guild_id),
                "bot_reply": bot_reply,
                "user_reaction": user_reaction,
                "context": context,
                "timestamp": now,
                "expires_at": expires_at
            })
            logging.info(f"Feedback recorded to MongoDB - Guild: {guild_id}, Reaction: {user_reaction}, ID: {result.inserted_id}")
            return True
        except Exception as e:
            logging.error(f"Error recording feedback: {e}")
            return False
    
    async def get_feedback_stats(
        self,
        guild_id: Optional[int] = None,
        days: int = 7
    ) -> Dict[str, Any]:
        """Get feedback statistics.
        
        Args:
            guild_id: Optional guild ID to filter by
            days: Number of days to look back
            
        Returns:
            Dict with feedback statistics
        """
        if not self.enabled:
            return {}
        
        try:
            cutoff = datetime.utcnow() - timedelta(days=days)
            match_filter = {"timestamp": {"$gte": cutoff}}
            
            if guild_id:
                match_filter["guild_id"] = str(guild_id)
            
            pipeline = [
                {"$match": match_filter},
                {"$group": {
                    "_id": "$user_reaction",
                    "count": {"$sum": 1}
                }}
            ]
            
            cursor = self.db.feedback.aggregate(pipeline)
            results = await cursor.to_list(length=100)
            
            stats = {item["_id"]: item["count"] for item in results}
            stats["total"] = sum(stats.values())
            return stats
        except Exception as e:
            logging.error(f"Error getting feedback stats: {e}")
            return {}
    
    # ===== Guild Statistics =====
    
    async def update_guild_stats(
        self,
        guild_id: int,
        stats: Dict[str, Any]
    ) -> bool:
        """Update guild statistics.
        
        Args:
            guild_id: Discord guild ID
            stats: Statistics dict to update
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            
            result = await self.db.guild_stats.update_one(
                {"guild_id": str(guild_id)},
                {
                    "$set": {
                        **stats,
                        "last_updated": now
                    }
                },
                upsert=True
            )
            logging.info(f"Guild stats updated in MongoDB - Guild: {guild_id}, Modified: {result.modified_count}")
            return True
        except Exception as e:
            logging.error(f"Error updating guild stats: {e}")
            return False
    
    async def get_guild_stats(self, guild_id: int) -> Dict[str, Any]:
        """Get guild statistics.
        
        Args:
            guild_id: Discord guild ID
            
        Returns:
            Guild stats dict or empty dict
        """
        if not self.enabled:
            return {}
        
        try:
            stats = await self.db.guild_stats.find_one({"guild_id": str(guild_id)})
            return stats or {}
        except Exception as e:
            logging.error(f"Error getting guild stats: {e}")
            return {}
    
    # ===== User Preferences =====
    
    async def update_user_preference(
        self,
        user_id: int,
        preferences: Dict[str, Any]
    ) -> bool:
        """Update user preferences.
        
        Args:
            user_id: Discord user ID
            preferences: Preferences dict to update
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            
            result = await self.db.user_preferences.update_one(
                {"user_id": str(user_id)},
                {
                    "$set": {
                        **preferences,
                        "last_interaction": now
                    },
                    "$inc": {
                        "interaction_count": 1
                    }
                },
                upsert=True
            )
            logging.info(f"User preferences updated in MongoDB - User: {user_id}, Modified: {result.modified_count}")
            return True
        except Exception as e:
            logging.error(f"Error updating user preferences: {e}")
            return False
    
    async def get_user_preference(self, user_id: int) -> Dict[str, Any]:
        """Get user preferences.
        
        Args:
            user_id: Discord user ID
            
        Returns:
            User preferences dict or empty dict
        """
        if not self.enabled:
            return {}
        
        try:
            prefs = await self.db.user_preferences.find_one({"user_id": str(user_id)})
            return prefs or {}
        except Exception as e:
            logging.error(f"Error getting user preferences: {e}")
            return {}
    
    # ===== Game Knowledge Management =====
    
    async def save_knowledge(
        self,
        topic: str,
        keyword: str,
        knowledge: str,
        sources: List[str]
    ) -> bool:
        """Save game knowledge to database.
        
        Args:
            topic: Topic name (e.g., "舞萌DX")
            keyword: Keyword for retrieval (e.g., "maimai", "舞萌")
            knowledge: Extracted knowledge summary
            sources: List of source URLs
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            
            result = await self.db.game_knowledge.update_one(
                {"keyword": keyword.lower()},
                {
                    "$set": {
                        "topic": topic,
                        "knowledge": knowledge,
                        "sources": sources,
                        "learned_at": now,
                        "last_used": now,
                        "use_count": 0
                    }
                },
                upsert=True
            )
            logging.info(f"Knowledge saved to MongoDB - Topic: {topic}, Keyword: {keyword}, Modified: {result.modified_count}")
            return True
        except Exception as e:
            logging.error(f"Error saving knowledge: {e}")
            return False
    
    async def get_knowledge(self, keyword: str) -> Optional[Dict[str, Any]]:
        """Retrieve knowledge by keyword.
        
        Args:
            keyword: Keyword to search for
            
        Returns:
            Knowledge dict or None if not found
        """
        if not self.enabled:
            return None
        
        try:
            knowledge = await self.db.game_knowledge.find_one(
                {"keyword": keyword.lower()}
            )
            
            if knowledge:
                # Update usage stats
                await self.db.game_knowledge.update_one(
                    {"keyword": keyword.lower()},
                    {
                        "$set": {"last_used": datetime.utcnow()},
                        "$inc": {"use_count": 1}
                    }
                )
                logging.info(f"Knowledge retrieved from MongoDB - Keyword: {keyword}, Uses: {knowledge.get('use_count', 0) + 1}")
            
            return knowledge
        except Exception as e:
            logging.error(f"Error getting knowledge: {e}")
            return None
    
    async def search_knowledge(self, keywords: List[str]) -> List[Dict[str, Any]]:
        """Search for knowledge by multiple keywords.
        
        Args:
            keywords: List of keywords to search
            
        Returns:
            List of matching knowledge dicts
        """
        if not self.enabled:
            return []
        
        try:
            # Search for any matching keyword
            keywords_lower = [kw.lower() for kw in keywords]
            cursor = self.db.game_knowledge.find(
                {"keyword": {"$in": keywords_lower}}
            )
            results = await cursor.to_list(length=10)
            
            logging.info(f"Knowledge search - Keywords: {keywords}, Found: {len(results)}")
            return results
        except Exception as e:
            logging.error(f"Error searching knowledge: {e}")
            return []
    
    async def delete_knowledge(self, keyword: str) -> bool:
        """Delete knowledge by keyword.
        
        Args:
            keyword: Keyword of knowledge to delete
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            result = await self.db.game_knowledge.delete_one(
                {"keyword": keyword.lower()}
            )
            logging.info(f"Knowledge deleted from MongoDB - Keyword: {keyword}, Deleted: {result.deleted_count}")
            return result.deleted_count > 0
        except Exception as e:
            logging.error(f"Error deleting knowledge: {e}")
            return False
    
    async def get_recent_game_categories(self, limit: int = 2, guild_id: Optional[int] = None) -> List[str]:
        """Get recently used game categories from knowledge base.
        
        Args:
            limit: Maximum number of categories to return (default: 2)
            guild_id: Optional guild ID to filter by server-specific knowledge
            
        Returns:
            List of category names (e.g., ["舞萌DX", "hades2", ...])
        """
        if not self.enabled:
            return []
        
        try:
            # Get recently used knowledge entries
            query = {}
            if guild_id:
                query["guild_id"] = guild_id
            
            cursor = self.db.game_knowledge.find(query).sort("last_used", -1).limit(limit * 2)
                    
            entries = await cursor.to_list(length=limit * 2)
            
            # Extract unique categories
            categories = []
            seen = set()
            
            for entry in entries:
                topic = entry.get('topic', '')
                # Extract category from topic (e.g., "迪拉熊（舞萌DX）" -> "舞萌DX")
                if '（' in topic and '）' in topic:
                    category = topic.split('（')[1].split('）')[0]
                    if category and category != '其他' and category not in seen:
                        categories.append(category)
                        seen.add(category)
                        if len(categories) >= limit:
                            break
            
            logging.info(f"Recent game categories retrieved: {categories}")
            return categories
        except Exception as e:
            logging.error(f"Error getting recent game categories: {e}")
            return []
    
    # ===== Memory Management =====
    
    async def save_memory(
        self,
        user_id: int,
        content: str,
        memory_type: str,
        importance: int,
        context: Dict[str, Any],
        expires_at: Optional[datetime] = None
    ) -> bool:
        """Save a memory to database.
        
        Args:
            user_id: Discord user ID
            content: Memory content
            memory_type: "short_term" or "long_term"
            importance: Importance level (1-4)
            context: Additional context dict
            expires_at: Expiration datetime (only for STM)
            
        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False
        
        try:
            now = datetime.utcnow()
            
            doc = {
                "user_id": str(user_id),
                "content": content,
                "memory_type": memory_type,
                "importance": importance,
                "context": context,
                "created_at": now
            }
            
            if expires_at:
                doc["expires_at"] = expires_at
            
            result = await self.db.user_memories.insert_one(doc)
            logging.debug(f"Memory saved to MongoDB - User: {user_id}, Type: {memory_type}, ID: {result.inserted_id}")
            return True
        except Exception as e:
            logging.error(f"Error saving memory: {e}")
            return False
    
    async def get_memories(
        self,
        user_id: int,
        memory_type: Optional[str] = None,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """Get memories for a user.
        
        Args:
            user_id: Discord user ID
            memory_type: Filter by memory type ("short_term" or "long_term"), or None for all
            limit: Maximum number of memories to return
            
        Returns:
            List of memory documents
        """
        if not self.enabled:
            return []
        
        try:
            query = {"user_id": str(user_id)}
            if memory_type:
                query["memory_type"] = memory_type
            
            cursor = self.db.user_memories.find(query).sort(
                "created_at", -1  # Most recent first
            ).limit(limit)
            
            memories = await cursor.to_list(length=limit)
            return memories
        except Exception as e:
            logging.error(f"Error getting memories for user {user_id}: {e}")
            return []
    
    async def close(self):
        """Close MongoDB connection."""
        if self.client:
            self.client.close()
            logging.info("MongoDB connection closed")


# Global instance
_mongodb_manager: Optional[MongoDBManager] = None


def get_mongodb_manager() -> MongoDBManager:
    """Get or create the global MongoDB manager instance."""
    global _mongodb_manager
    if _mongodb_manager is None:
        _mongodb_manager = MongoDBManager()
    return _mongodb_manager
