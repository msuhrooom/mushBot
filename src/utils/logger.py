import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        )
    )

    # Clear existing handlers (important when reloading)
    if root.handlers:
        root.handlers.clear()

    root.addHandler(handler)

    # ---- Discord logging ----
    logging.getLogger("discord").setLevel(logging.DEBUG)
    logging.getLogger("discord.gateway").setLevel(logging.DEBUG)
    logging.getLogger("discord.voice_client").setLevel(logging.DEBUG)
    logging.getLogger("discord.player").setLevel(logging.DEBUG)
    logging.getLogger("discord.sinks").setLevel(logging.DEBUG)

    # ---- Reduce noise from unrelated libs ----
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)