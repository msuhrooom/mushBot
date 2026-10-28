"""Manage simple AI chat sessions per user with MongoDB support."""

import json
import os
import asyncio
from typing import Dict, Optional
import logging

from services.mongodb_manager import get_mongodb_manager


class SessionManager:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "ai_sessions.json")
        os.makedirs(self.data_dir, exist_ok=True)
        
        # JSON file fallback
        self._sessions: Dict[str, dict] = self._load()
        
        # MongoDB manager
        self.mongo = get_mongodb_manager()
        
        # Cache for reducing MongoDB calls
        self._cache: Dict[str, dict] = {}
    
    def _load(self) -> Dict[str, dict]:
        """Load sessions from JSON file (fallback)."""
        if not os.path.exists(self.path):
            return {}
        with open(self.path, "r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError:
                return {}

    def _save(self) -> None:
        """Save sessions to JSON file (fallback)."""
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(self._sessions, handle, ensure_ascii=True, indent=2)

    def get_session(self, user_id: int) -> dict:
        """Get session synchronously (blocks for MongoDB call).
        
        Note: This is kept synchronous for backward compatibility.
        Prefer using get_session_async in async contexts.
        """
        # Check cache first
        cache_key = str(user_id)
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        # Try MongoDB if enabled
        if self.mongo.enabled:
            try:
                loop = asyncio.get_event_loop()
                session = loop.run_until_complete(self.mongo.get_session(user_id))
                self._cache[cache_key] = session
                return session
            except Exception as e:
                logging.warning(f"MongoDB get failed, using JSON fallback: {e}")
        
        # Fallback to JSON file
        session = self._sessions.setdefault(str(user_id), {"messages": []})
        return session
    
    async def get_session_async(self, user_id: int) -> dict:
        """Get session asynchronously (preferred in async contexts)."""
        # Check cache first
        cache_key = str(user_id)
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        # Try MongoDB if enabled
        if self.mongo.enabled:
            try:
                session = await self.mongo.get_session(user_id)
                self._cache[cache_key] = session
                return session
            except Exception as e:
                logging.warning(f"MongoDB get failed, using JSON fallback: {e}")
        
        # Fallback to JSON file
        session = self._sessions.setdefault(str(user_id), {"messages": []})
        return session

    def save_session(self, user_id: int, session: dict) -> None:
        """Save session synchronously (blocks for MongoDB call).
        
        Note: This is kept synchronous for backward compatibility.
        Prefer using save_session_async in async contexts.
        """
        cache_key = str(user_id)
        self._cache[cache_key] = session
        
        # Try MongoDB if enabled
        if self.mongo.enabled:
            try:
                loop = asyncio.get_event_loop()
                success = loop.run_until_complete(self.mongo.save_session(user_id, session))
                if success:
                    return
            except Exception as e:
                logging.warning(f"MongoDB save failed, using JSON fallback: {e}")
        
        # Fallback to JSON file
        self._sessions[str(user_id)] = session
        self._save()
    
    async def save_session_async(self, user_id: int, session: dict) -> None:
        """Save session asynchronously (preferred in async contexts)."""
        cache_key = str(user_id)
        self._cache[cache_key] = session
        
        # Try MongoDB if enabled
        if self.mongo.enabled:
            try:
                success = await self.mongo.save_session(user_id, session)
                if success:
                    return
            except Exception as e:
                logging.warning(f"MongoDB save failed, using JSON fallback: {e}")
        
        # Fallback to JSON file
        self._sessions[str(user_id)] = session
        self._save()
