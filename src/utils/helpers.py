"""Helper functions used across the bot."""

from typing import Iterable, List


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
