"""Manage simple AI chat sessions per user."""

import json
import os
from typing import Dict


class SessionManager:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "ai_sessions.json")
        os.makedirs(self.data_dir, exist_ok=True)
        self._sessions: Dict[str, dict] = self._load()

    def _load(self) -> Dict[str, dict]:
        if not os.path.exists(self.path):
            return {}
        with open(self.path, "r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError:
                return {}

    def _save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(self._sessions, handle, ensure_ascii=True, indent=2)

    def get_session(self, user_id: int) -> dict:
        return self._sessions.setdefault(str(user_id), {"messages": []})

    def save_session(self, user_id: int, session: dict) -> None:
        self._sessions[str(user_id)] = session
        self._save()
