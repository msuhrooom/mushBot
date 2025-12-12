"""Helper functions used across the bot."""

from typing import Iterable, List
import asyncio

async def wait_for_voice_ready(vc, timeout=3.0):
    start = asyncio.get_event_loop().time()
    while True:
        if vc.is_connected():
            return True
        if asyncio.get_event_loop().time() - start > timeout:
            return False
        await asyncio.sleep(0.05)

def chunk(iterable: Iterable, size: int) -> List[list]:
    """Split an iterable into fixed-size chunks."""
    bucket: list = []
    result: List[list] = []
    for item in iterable:
        bucket.append(item)
        if len(bucket) >= size:
            result.append(bucket)
            bucket = []
    if bucket:
        result.append(bucket)
    return result
