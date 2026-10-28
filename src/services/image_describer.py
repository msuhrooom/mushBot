"""Image describer — calls a vision-capable LLM to describe Discord image attachments."""

from __future__ import annotations

import base64
import logging
from typing import Optional

import httpx

logger = logging.getLogger("image_describer")

_DESCRIBE_PROMPT = "用一句话描述这张图的主要内容，20字以内，口语化，不要以「图片」开头"

# Max image size to download (8 MB); anything larger is skipped.
_MAX_IMAGE_BYTES = 8 * 1024 * 1024


class ImageDescriber:
    """Describes images via any OpenAI-compatible vision API (e.g. Gemini, GPT-4o-mini).

    Images are downloaded locally first and sent as base64 data-URLs, which avoids
    issues where the vision API cannot fetch Discord CDN URLs directly.
    """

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

        logger.debug("[vision] downloading image: %s", image_url[:80])
        try:
            data_url = await self._to_data_url(image_url)
        except Exception:
            logger.warning("[vision] Failed to download image: %s", image_url[:80], exc_info=True)
            return None

        logger.debug("[vision] calling %s (base64 data-url)", self._model)
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _DESCRIBE_PROMPT},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
            # gemini-2.5-flash 是 thinking model，thinking tokens 也计入 max_tokens。
            # 原来 60 几乎全被推理占掉，实际输出只剩 2-3 个字；改成 1024 保证有足够空间。
            "max_tokens": 1024,
            "temperature": 0.3,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(self._base_url, headers=headers, json=payload)
                resp.raise_for_status()
                result = resp.json()
            description = result["choices"][0]["message"]["content"].strip()
            logger.info("[vision] %s → %s", image_url[:60], description)
            return description or None
        except Exception:
            logger.warning("[vision] Failed to describe image: %s", image_url[:60], exc_info=True)
            return None

    @staticmethod
    async def _to_data_url(image_url: str) -> str:
        """Download *image_url* and return a base64 data-URL string."""
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(image_url)
            resp.raise_for_status()

        if len(resp.content) > _MAX_IMAGE_BYTES:
            raise ValueError(f"Image too large: {len(resp.content)} bytes")

        mime = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
        b64 = base64.b64encode(resp.content).decode()
        return f"data:{mime};base64,{b64}"
