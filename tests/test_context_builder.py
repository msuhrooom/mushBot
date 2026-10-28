"""Test script for Context Builder."""

import sys
sys.path.insert(0, 'src')

from datetime import datetime, timedelta
from chat.context.context_builder import (
    ContextBuilder, 
    BotState, 
    MessageContext,
    ConversationContext
)

def test_context_builder():
    """Test the context builder with sample data."""
    
    print("=" * 60)
    print("Testing Context Builder")
    print("=" * 60)
    
    # Create builder
    builder = ContextBuilder(bot_name="菇菇")
    
    # Create sample messages
    now = datetime.now()
    messages = [
        MessageContext(
            author_name="Alice",
            author_id=123,
            content="今天天气真好啊",
            timestamp=now - timedelta(minutes=5),
            has_image=False,
            has_link=False
        ),
        MessageContext(
            author_name="Bob",
            author_id=456,
            content="是啊，我们去公园吧",
            timestamp=now - timedelta(minutes=4),
            has_image=False,
            has_link=False
        ),
        MessageContext(
            author_name="Alice",
            author_id=123,
            content="好啊！",
            timestamp=now - timedelta(minutes=3),
            has_image=False,
            has_link=False,
            is_reply_to_bot=False
        ),
        MessageContext(
            author_name="Charlie",
            author_id=789,
            content="@菇菇 你要来吗？",
            timestamp=now - timedelta(minutes=2),
            has_image=False,
            has_link=False,
            is_reply_to_bot=True
        ),
        MessageContext(
            author_name="Alice",
            author_id=123,
            content="看这个链接 https://example.com/cool-photo",
            timestamp=now - timedelta(minutes=1),
            has_image=False,
            has_link=True
        ),
    ]
    
    # Create bot state
    bot_state = BotState(
        mood="happy",
        bot_focus_count=1,
        last_reply_time=0.0,
        cooldown_count=0,
        recent_joke=False
    )
    
    # Build context
    context = ConversationContext(
        recent_messages=messages,
        bot_state=bot_state,
        guild_name="测试服务器",
        channel_name="闲聊"
    )
    
    # Add some memory and expression hints
    context.memory_snippets = [
        "Alice 喜欢户外活动",
        "上次讨论过去海边"
    ]
    
    context.expression_hints = [
        "当同意时：用'对头'而不是'是的'",
        "当兴奋时：用'哇塞'",
        "保持随意和口语化"
    ]
    
    # Format for prompt
    prompt = context.format_for_prompt(
        include_time=True,
        include_context_header=True,
        max_messages=10
    )
    
    print("\n" + "=" * 60)
    print("Generated Prompt:")
    print("=" * 60)
    print(prompt)
    print("=" * 60)
    
    # Test without context header
    print("\n" + "=" * 60)
    print("Prompt without header (minimal):")
    print("=" * 60)
    prompt_minimal = context.format_for_prompt(
        include_time=False,
        include_context_header=False,
        max_messages=3
    )
    print(prompt_minimal)
    print("=" * 60)
    
    print("\n✅ Context Builder test complete!")
    print("\nKey Features Demonstrated:")
    print("  - Message formatting with timestamps")
    print("  - Bot state tracking (mood, focus count)")
    print("  - Special markers (📷 for images, 🔗 for links, @mentions)")
    print("  - Memory snippets integration")
    print("  - Expression hints integration")
    print("  - Flexible formatting options")


if __name__ == "__main__":
    test_context_builder()
