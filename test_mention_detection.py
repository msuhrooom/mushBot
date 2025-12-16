"""Test mention detection - verify bot only responds to its own mentions."""

import sys
sys.path.insert(0, 'src')

from datetime import datetime
from chat.context.context_builder import (
    ContextBuilder, 
    BotState, 
    MessageContext,
    ConversationContext
)

def test_mention_detection():
    """Test that bot correctly identifies mentions."""
    
    print("=" * 70)
    print("Testing Mention Detection")
    print("=" * 70)
    
    # Bot's user ID (example)
    BOT_USER_ID = 1449975034276700000
    OTHER_USER_ID = 770774543148384256
    
    # Test cases
    test_cases = [
        {
            "name": "Message mentioning bot",
            "content": f"<@{BOT_USER_ID}> 你好",
            "should_show_mention": True
        },
        {
            "name": "Message mentioning other user",
            "content": f"<@{OTHER_USER_ID}> 你好",
            "should_show_mention": False
        },
        {
            "name": "Message with both mentions",
            "content": f"<@{OTHER_USER_ID}> <@{BOT_USER_ID}>",
            "should_show_mention": True
        },
        {
            "name": "Message with no mentions",
            "content": "普通消息",
            "should_show_mention": False
        },
    ]
    
    for i, test in enumerate(test_cases, 1):
        print(f"\n📋 Test {i}: {test['name']}")
        print("-" * 70)
        print(f"Content: {test['content']}")
        
        # Create message context
        msg = MessageContext(
            author_name="TestUser",
            author_id=12345,
            content=test['content'],
            timestamp=datetime.now(),
            has_image=False,
            has_link=False,
            is_reply_to_bot=False
        )
        
        # Create conversation context with bot_user_id
        context = ConversationContext(
            recent_messages=[msg],
            bot_state=BotState(),
            bot_user_id=BOT_USER_ID
        )
        
        # Format the message with bot_user_id
        readable = msg.to_readable(include_time=False, bot_user_id=BOT_USER_ID)
        print(f"Formatted: {readable}")
        
        # Check if mention marker is present
        has_mention_marker = "@菇菇" in readable
        
        if has_mention_marker == test['should_show_mention']:
            print("✅ PASS - Mention detection correct")
        else:
            print(f"❌ FAIL - Expected mention marker: {test['should_show_mention']}, Got: {has_mention_marker}")
        
        # Also test the context formatting
        formatted_context = context.format_for_prompt(include_time=False)
        print(f"\nContext includes bot ID: {'你的用户ID' in formatted_context}")
    
    print("\n" + "=" * 70)
    print("✨ Mention detection test complete!")
    print("=" * 70)


if __name__ == "__main__":
    test_mention_detection()
