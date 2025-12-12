"""Main entry point for the Discord bot."""

import asyncio
import logging
import discord
from discord.ext import commands

from config import load_config
from cogs import register_cogs
from utils.logger import setup_logging


def create_bot(cfg) -> commands.Bot:
    """Create and configure the bot instance."""
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix=cfg.prefix, intents=intents, help_command=None)
    return bot


async def main() -> None:
    cfg = load_config()
    setup_logging()
    bot = create_bot(cfg)
    await register_cogs(bot, cfg)
    logging.info("Starting bot with prefix '%s'", cfg.prefix)
    async with bot:
        await bot.start(cfg.token)


if __name__ == "__main__":
    asyncio.run(main())
