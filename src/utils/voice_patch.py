"""Monkey-patch discord.py voice to tolerate empty mode lists from the gateway."""

import logging

log = logging.getLogger(__name__)


def _patch(cls) -> None:
    """Patch a DiscordVoiceWebSocket class to fall back to supported modes."""
    if not hasattr(cls, "initial_connection"):
        return
    original = cls.initial_connection

    async def initial_connection(self, data):
        if not data.get("modes"):
            data = dict(data)
            data["modes"] = list(getattr(self._connection, "supported_modes", ()))
            log.warning(
                "Voice gateway returned no modes; using fallback supported modes: %s",
                ", ".join(data["modes"]),
            )
        return await original(self, data)

    cls.initial_connection = initial_connection


def ensure_voice_modes_fallback() -> None:
    """Apply the fallback patch to voice websocket classes."""
    try:
        from discord.gateway import DiscordVoiceWebSocket as GWVoiceWS

        _patch(GWVoiceWS)
    except Exception as exc:  # noqa: BLE001
        log.debug("Voice gateway patch skipped: %s", exc)

    try:
        from discord.voice_client import DiscordVoiceWebSocket as VCVoiceWS

        _patch(VCVoiceWS)
    except Exception as exc:  # noqa: BLE001
        log.debug("Voice client patch skipped: %s", exc)
