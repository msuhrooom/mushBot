"""Background tasks for mushBot."""

import logging
from manager.async_task_manager import AsyncTask
from services.mongodb_manager import get_mongodb_manager

logger = logging.getLogger("tasks")


class MongoDBCleanupTask(AsyncTask):
    """Periodic task to log MongoDB connection status."""
    
    def __init__(self):
        # Run every 5 minutes (300 seconds)
        super().__init__(
            task_name="MongoDBCleanupTask",
            wait_before_start=60,  # Wait 1 minute before first run
            run_interval=300  # Run every 5 minutes
        )
        self.mongo = get_mongodb_manager()
    
    async def run(self):
        """Check and log MongoDB status."""
        if self.mongo.enabled:
            logger.info("MongoDB connection active - TTL indexes handling automatic cleanup")
        else:
            logger.debug("MongoDB not enabled, skipping cleanup check")


class SessionSaveTask(AsyncTask):
    """Placeholder for future session auto-save task."""
    
    def __init__(self):
        # Run every 30 seconds
        super().__init__(
            task_name="SessionSaveTask", 
            wait_before_start=10,
            run_interval=30
        )
    
    async def run(self):
        """Auto-save sessions (placeholder for now)."""
        # This will be implemented when we migrate session auto-save
        pass
