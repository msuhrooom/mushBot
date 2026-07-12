"""Main entry point for the Discord bot."""

import asyncio
import logging
import discord
from discord.ext import commands

from config import load_config
from cogs import register_cogs
from utils.logger import setup_logging
from services.mongodb_manager import get_mongodb_manager
from services.app_services import build_app_services
from services.tasks import MongoDBCleanupTask
from services.learning_task import UserLearningTask
from manager.async_task_manager import async_task_manager
from common.events import event_manager, EventType
from chat.mood.mood_manager import mood_manager


def create_bot(cfg) -> commands.Bot:
    """Create and configure the bot instance."""
    intents = discord.Intents.default()
    intents.message_content = True
    # debug_guilds 非空时，slash 命令只注册到这些服务器，改动秒生效（调试期强烈建议配）；
    # 为空则走全局注册，最长要 1 小时才在所有服务器铺开。
    bot = commands.Bot(
        command_prefix=cfg.prefix,
        intents=intents,
        help_command=None,
        debug_guilds=list(cfg.debug_guilds) or None,
    )
    return bot


async def graceful_shutdown(mongo):
    """Gracefully shutdown all systems."""
    logger = logging.getLogger("bot")
    logger.info("Starting graceful shutdown...")
    
    try:
        # Fire ON_STOP event
        await event_manager.fire(EventType.ON_STOP)
        
        # Stop Mood Manager
        await mood_manager.stop()
        
        # Stop all async tasks
        await async_task_manager.stop_and_wait_all_tasks()
        
        # Close MongoDB connection
        if mongo.enabled:
            await mongo.close()
        
        # Cancel remaining tasks
        remaining_tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if remaining_tasks:
            logger.info(f"Cancelling {len(remaining_tasks)} remaining tasks...")
            for task in remaining_tasks:
                if not task.done():
                    task.cancel()
            
            # Wait with timeout
            try:
                await asyncio.wait_for(
                    asyncio.gather(*remaining_tasks, return_exceptions=True),
                    timeout=15.0
                )
                logger.info("All remaining tasks cancelled")
            except asyncio.TimeoutError:
                logger.warning("Timeout waiting for tasks to cancel")
            except Exception as e:
                logger.error(f"Error cancelling tasks: {e}")
        
        logger.info("Graceful shutdown complete")
    
    except Exception as e:
        logger.error(f"Error during shutdown: {e}", exc_info=True)


async def main() -> None:
    cfg = load_config()
    setup_logging()
    logger = logging.getLogger("bot")
    
    # Initialize MongoDB if configured
    mongo = get_mongodb_manager()
    if mongo.enabled:
        await mongo.setup_indexes()
        logger.info("MongoDB initialized and indexes created")
    else:
        logger.info("MongoDB not configured, using JSON file storage")

    services = build_app_services(cfg, mongo)
    await services.setup_indexes()
    logger.info("Application services initialized")
    
    bot = create_bot(cfg)
    await register_cogs(bot, cfg, services)
    logger.info("Starting bot with prefix '%s'", cfg.prefix)
    
    # Register background tasks
    if mongo.enabled:
        await async_task_manager.add_task(MongoDBCleanupTask())
        await async_task_manager.add_task(UserLearningTask(
            memory_manager=services.memory_manager,
            user_profiler=services.user_profiler
        ))
        logger.info("Registered background tasks (cleanup + learning)")
    
    # Start Mood Manager
    await mood_manager.start()
    logger.info("Mood Manager started")
    
    # Fire ON_START event
    await event_manager.fire(EventType.ON_START)
    logger.info("Bot initialization complete")
    
    try:
        async with bot:
            await bot.start(cfg.token)
    except KeyboardInterrupt:
        logger.warning("Received interrupt signal")
    finally:
        await graceful_shutdown(mongo)


if __name__ == "__main__":
    asyncio.run(main())
