"""Placeholder AI engine for chat responses."""


class AIEngine:
    def generate_reply(self, prompt: str, session: dict | None = None) -> str:
        """Return a deterministic placeholder reply."""
        history_note = f" (session messages: {len(session.get('messages', []))})" if session else ""
        return f"Echo: {prompt}{history_note}"

    def reply(self, user_id: int, prompt: str) -> str:
        """Simple compatibility wrapper used by voice chat."""
        return self.generate_reply(prompt, session=None)


# Module-level instance for code paths that import `ai`.
ai = AIEngine()
