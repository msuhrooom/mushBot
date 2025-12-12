"""Persist simple user language preferences."""

import json
import os
from typing import Dict


class LanguageManager:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "user_lang.json")
        os.makedirs(self.data_dir, exist_ok=True)
        self._cache: Dict[str, str] = self._load()

    def _load(self) -> Dict[str, str]:
        if not os.path.exists(self.path):
            return {}
        with open(self.path, "r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError:
                return {}

    def _save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(self._cache, handle, ensure_ascii=True, indent=2)

    def set_language(self, user_id: int, lang: str) -> None:
        self._cache[str(user_id)] = lang
        self._save()

    def get_language(self, user_id: int) -> str | None:
        return self._cache.get(str(user_id))

    # Convenience aliases used by some modules
    def set(self, user_id: int, lang: str) -> None:
        self.set_language(user_id, lang)

    def get(self, user_id: int) -> str | None:
        return self.get_language(user_id)


# Module-level instance for simple imports
lang_manager = LanguageManager("data")
