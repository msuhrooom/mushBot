"""Monkey-patch discord.py voice to tolerate empty mode lists from the gateway."""

import logging

log = logging.getLogger(__name__)


def _patch_gateway() -> None:
    """Patch DiscordVoiceWebSocket.initial_connection to fall back to supported modes."""
    try:
        from discord.gateway import DiscordVoiceWebSocket  # type: ignore
    except Exception as exc:  # noqa: BLE001
        log.debug("Voice gateway patch skipped: %s", exc)
        return

    if getattr(DiscordVoiceWebSocket, "_mode_patch_applied", False):
        return

    original = DiscordVoiceWebSocket.initial_connection

    async def initial_connection(self, data):
        if not data.get("modes"):
            data = dict(data)
            modes = list(getattr(self._connection, "supported_modes", ()))
            if not modes:
                # Force a sane default if the client reports none
                modes = ["xsalsa20_poly1305"]
            data["modes"] = modes
            log.warning(
                "Voice gateway returned no modes; using fallback supported modes: %s",
                ", ".join(modes),
            )
        return await original(self, data)

    DiscordVoiceWebSocket.initial_connection = initial_connection
    DiscordVoiceWebSocket._mode_patch_applied = True
    log.info("Patched DiscordVoiceWebSocket for empty mode fallback.")


def ensure_voice_modes_fallback() -> None:
    """Apply the fallback patch to the Discord voice gateway websocket."""
    _patch_gateway()
