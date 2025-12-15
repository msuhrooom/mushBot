"""Async task manager for centralized task lifecycle management."""

from abc import abstractmethod
import asyncio
from asyncio import Task, Event, Lock
from typing import Callable, Dict, Optional
import logging

logger = logging.getLogger("async_task_manager")


class AsyncTask:
    """Base class for async tasks."""

    def __init__(
        self, 
        task_name: Optional[str] = None, 
        wait_before_start: int = 0, 
        run_interval: int = 0
    ):
        self.task_name: str = task_name or self.__class__.__name__
        """Task name"""

        self.wait_before_start: int = wait_before_start
        """Wait time before starting task (seconds, 0 = no wait)"""

        self.run_interval: int = run_interval
        """Interval between runs (seconds, 0 = run once)"""

    @abstractmethod
    async def run(self):
        """Task execution logic - must be implemented by subclass."""
        pass

    async def start_task(self, abort_flag: asyncio.Event):
        """Start the task with optional wait and interval."""
        if self.wait_before_start > 0:
            await asyncio.sleep(self.wait_before_start)

        while not abort_flag.is_set():
            await self.run()
            if self.run_interval > 0:
                await asyncio.sleep(self.run_interval)
            else:
                break


class AsyncTaskManager:
    """Manager for async tasks with lifecycle management."""

    def __init__(self):
        self.tasks: Dict[str, Task] = {}
        """Active tasks"""

        self.abort_flag: Event = Event()
        """Global abort flag for all tasks"""

        self._lock: Lock = Lock()
        """Async lock for thread-safe operations"""

    def _remove_task_callback(self, task: Task):
        """Callback: Remove task after completion."""
        task_name = task.get_name()
        if task_name in self.tasks:
            del self.tasks[task_name]
            logger.debug(f"Removed task '{task_name}'")
        else:
            logger.warning(f"Attempted to remove non-existent task '{task_name}'")

    @staticmethod
    def _default_finish_callback(task: Task):
        """Callback: Default task completion handler."""
        try:
            task.result()
            logger.debug(f"Task '{task.get_name()}' completed")
        except asyncio.CancelledError:
            logger.debug(f"Task '{task.get_name()}' was cancelled")
        except Exception as e:
            logger.error(f"Task '{task.get_name()}' raised exception: {e}", exc_info=True)

    async def add_task(
        self, 
        task: AsyncTask, 
        callback: Optional[Callable[[asyncio.Task], None]] = None
    ):
        """Add a task to the manager."""
        if not isinstance(task, AsyncTask):
            raise TypeError(f"task '{task.__class__.__name__}' must be an AsyncTask subclass")

        async with self._lock:
            if task.task_name in self.tasks:
                logger.warning(f"Task '{task.task_name}' already exists, cancelling and replacing")
                old_task = self.tasks[task.task_name]
                old_task.cancel()

                # Wait for old task to complete with timeout
                try:
                    await asyncio.wait_for(old_task, timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning(f"Timeout waiting for task '{task.task_name}' to complete")
                except asyncio.CancelledError:
                    logger.info(f"Task '{task.task_name}' cancelled successfully")
                except Exception as e:
                    logger.error(f"Error waiting for task '{task.task_name}': {e}")

                logger.info(f"Replaced task '{task.task_name}'")

            # Create new task
            task_inst = asyncio.create_task(task.start_task(self.abort_flag))
            task_inst.set_name(task.task_name)
            task_inst.add_done_callback(self._remove_task_callback)
            task_inst.add_done_callback(callback or self._default_finish_callback)

            self.tasks[task.task_name] = task_inst
            logger.debug(f"Started task '{task.task_name}'")

    def get_tasks_status(self) -> Dict[str, Dict[str, str]]:
        """Get status of all tasks."""
        return {
            task_name: {"status": "done" if task.done() else "running"}
            for task_name, task in self.tasks.items()
        }

    async def stop_and_wait_all_tasks(self):
        """Stop all tasks and wait for completion."""
        async with self._lock:
            # Set abort flag
            self.abort_flag.set()

            # Collect task references
            task_items = list(self.tasks.items())

            # Cancel all tasks
            for name, inst in task_items:
                if not inst.done():
                    try:
                        inst.cancel()
                        logger.debug(f"Requested cancellation of task '{name}'")
                    except Exception as e:
                        logger.warning(f"Error cancelling task '{name}': {e}")

            # Wait for all tasks with timeout
            for task_name, task_inst in task_items:
                if not task_inst.done():
                    try:
                        await asyncio.wait_for(task_inst, timeout=10.0)
                        logger.debug(f"Task '{task_name}' completed")
                    except asyncio.TimeoutError:
                        logger.warning(f"Timeout waiting for task '{task_name}'")
                    except asyncio.CancelledError:
                        logger.info(f"Task '{task_name}' cancelled")
                    except Exception as e:
                        logger.error(f"Task '{task_name}' error: {e}", exc_info=True)

            # Clear tasks
            self.tasks.clear()
            self.abort_flag.clear()
            logger.info("All async tasks stopped")

    def debug_task_status(self):
        """Debug: Print task status information."""
        logger.info("=== Async Task Debug Info ===")
        logger.info(f"Active tasks: {len(self.tasks)}")
        logger.info(f"Abort flag: {self.abort_flag.is_set()}")

        for task_name, task in self.tasks.items():
            status = []
            if task.done():
                status.append("completed")
                if task.cancelled():
                    status.append("cancelled")
                elif task.exception():
                    status.append(f"exception: {task.exception()}")
                else:
                    status.append("success")
            else:
                status.append("running")

            logger.info(f"Task '{task_name}': {', '.join(status)}")

        all_tasks = asyncio.all_tasks()
        logger.info(f"Total asyncio tasks in loop: {len(all_tasks)}")
        logger.info("=== End Debug Info ===")


# Global instance
async_task_manager = AsyncTaskManager()
"""Global async task manager instance"""
