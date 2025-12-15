"""Event system for mushBot."""

from enum import Enum
from typing import Callable, Awaitable, List, Dict, Any
import asyncio
import logging

logger = logging.getLogger("events")


class EventType(Enum):
    """Event types for the bot lifecycle."""
    ON_START = "on_start"
    ON_STOP = "on_stop"
    ON_MESSAGE = "on_message"
    ON_COMMAND = "on_command"


EventHandler = Callable[[Dict[str, Any]], Awaitable[None]]


class EventManager:
    """Manager for event-driven architecture."""

    def __init__(self):
        self._handlers: Dict[EventType, List[EventHandler]] = {
            event_type: [] for event_type in EventType
        }

    def register(self, event_type: EventType, handler: EventHandler):
        """Register an event handler.
        
        Args:
            event_type: Type of event to listen for
            handler: Async function to call when event fires
        """
        if event_type not in self._handlers:
            self._handlers[event_type] = []
        
        self._handlers[event_type].append(handler)
        logger.debug(f"Registered handler for {event_type.value}")

    def unregister(self, event_type: EventType, handler: EventHandler):
        """Unregister an event handler.
        
        Args:
            event_type: Type of event
            handler: Handler to remove
        """
        if event_type in self._handlers and handler in self._handlers[event_type]:
            self._handlers[event_type].remove(handler)
            logger.debug(f"Unregistered handler for {event_type.value}")

    async def fire(self, event_type: EventType, event_data: Dict[str, Any] = None):
        """Fire an event and call all registered handlers.
        
        Args:
            event_type: Type of event to fire
            event_data: Optional data to pass to handlers
        """
        event_data = event_data or {}
        handlers = self._handlers.get(event_type, [])
        
        if not handlers:
            logger.debug(f"No handlers registered for {event_type.value}")
            return

        logger.info(f"Firing event: {event_type.value} ({len(handlers)} handlers)")
        
        # Call all handlers concurrently
        results = await asyncio.gather(
            *[handler(event_data) for handler in handlers],
            return_exceptions=True
        )
        
        # Log any errors
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(
                    f"Handler {i} for {event_type.value} raised exception: {result}",
                    exc_info=result
                )

    def clear_handlers(self, event_type: EventType = None):
        """Clear handlers for a specific event type or all events.
        
        Args:
            event_type: Event type to clear, or None to clear all
        """
        if event_type:
            self._handlers[event_type] = []
            logger.debug(f"Cleared handlers for {event_type.value}")
        else:
            for et in EventType:
                self._handlers[et] = []
            logger.debug("Cleared all event handlers")


# Global instance
event_manager = EventManager()
"""Global event manager instance"""
