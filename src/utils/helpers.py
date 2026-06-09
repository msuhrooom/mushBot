"""Helper functions used across the bot."""

from typing import Iterable, List
import asyncio

import discord


def is_public_channel(channel: "discord.abc.GuildChannel") -> bool:
    """频道是否对 @everyone（默认角色）可见——扫描公开频道时用。

    私密/限定身份组的频道会把 @everyone 的 view_channel 关掉，据此判断。
    """
    return channel.permissions_for(channel.guild.default_role).view_channel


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
