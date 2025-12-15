"""Configuration handling for the bot."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass
class Config:
    token: str
    prefix: str
    default_lang: str
    data_dir: str = "data"
    mongodb_uri: str = ""


def load_config() -> Config:
    """Load environment variables into a Config object."""
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set in the environment or .env file")

    prefix = os.getenv("COMMAND_PREFIX", "!")
    default_lang = os.getenv("DEFAULT_LANG", "en")
    data_dir = os.getenv("DATA_DIR", "data")
    mongodb_uri = os.getenv("MONGODB_URI", "")

    return Config(
        token=token,
        prefix=prefix,
        default_lang=default_lang,
        data_dir=data_dir,
        mongodb_uri=mongodb_uri,
    )
