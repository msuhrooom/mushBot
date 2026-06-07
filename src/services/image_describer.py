"""Image describer — calls a vision-capable LLM to describe Discord image attachments."""

from __future__ import annotations

import logging
from typing import Optional

import httpx

logger = logging.getLogger("image_describer")

_DESCRIBE_PROMPT = "用一句话描述这张图的主要内容，20字以内，口语化，不要以「图片」开头"


class ImageDescriber:
    """Describes images via any OpenAI-compatible vision API (e.g. Gemini, GPT-4o-mini)."""

    def __init__(self, api_key: str, model: str, base_url: str) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url

    @property
    def is_available(self) -> bool:
        return bool(self._api_key)

    async def describe(self, image_url: str) -> Optional[str]:
        """Return a one-sentence Chinese description of the image, or None on failure."""
        if not self.is_available:
            return None

        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _DESCRIBE_PROMPT},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }
            ],
            "max_tokens": 60,
            "temperature": 0.3,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self._base_url, headers=headers, json=payload)
                resp.raise_for_status()
                result = resp.json()
            description = result["choices"][0]["message"]["content"].strip()
            logger.debug("[vision] %s → %s", image_url[:60], description)
            return description or None
        except Exception:
            logger.warning("[vision] Failed to describe image: %s", image_url[:60], exc_info=True)
            return None
