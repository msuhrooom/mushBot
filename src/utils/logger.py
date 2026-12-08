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
    # gateway/client/http 的 DEBUG 是心跳和每个 HTTP 请求，一天十几 MB，把自家日志淹掉；
    # 语音相关的三个保留 DEBUG，只在真用语音时才出声，排查语音问题要靠它们。
    logging.getLogger("discord").setLevel(logging.INFO)
    logging.getLogger("discord.voice_client").setLevel(logging.DEBUG)
    logging.getLogger("discord.player").setLevel(logging.DEBUG)
    logging.getLogger("discord.sinks").setLevel(logging.DEBUG)

    # ---- Reduce noise from unrelated libs ----
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)