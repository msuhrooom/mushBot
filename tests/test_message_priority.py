"""Test message prioritization - verify latest message gets priority over context."""

import sys
import os

# Add src to path - need to be careful with imports to avoid discord
src_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'src')
sys.path.insert(0, src_path)

# Import planner and context modules directly
import importlib.util

# Load planner module
planner_spec = importlib.util.spec_from_file_location(
    "planner",
    os.path.join(src_path, "chat", "brain", "planner.py")
)
planner_module = importlib.util.module_from_spec(planner_spec)
sys.modules['planner'] = planner_module
planner_spec.loader.exec_module(planner_module)

# Load context_builder module
context_spec = importlib.util.spec_from_file_location(
    "context_builder_test",
    os.path.join(src_path, "chat", "context", "context_builder.py")
)
context_module = importlib.util.module_from_spec(context_spec)
# Mock discord module before loading
sys.modules['discord'] = type(
    'MockDiscord',
    (),
    {
        'Message': type('Message', (), {}),
        'User': type('User', (), {}),
    },
)()
sys.modules['context_builder_test'] = context_module
context_spec.loader.exec_module(context_module)

from datetime import datetime

# Import from loaded modules
BrainPlanner = planner_module.BrainPlanner
PlannerDecision = planner_module.PlannerDecision
ActionType = planner_module.ActionType
ConversationContext = context_module.ConversationContext
MessageContext = context_module.MessageContext
BotState = context_module.BotState


def create_test_context(messages_content: list[tuple[str, int, str]]) -> ConversationContext:
    """Create a test conversation context.
    
    Args:
        messages_content: List of (author_name, content_length, content) tuples
        
    Returns:
        ConversationContext for testing
    """
    messages = []
    for i, (author, content_len, content) in enumerate(messages_content):
        # Generate content if not provided
        if content is None:
            content = "聊天内容" * (content_len // 4)
        
        messages.append(MessageContext(
            author_name=author,
            author_id=1000 + i,
            content=content,
            timestamp=datetime.now(),
            has_image=False,
            has_link=False,
            is_reply_to_bot=False
        ))
    
    return ConversationContext(
        recent_messages=messages,
        bot_state=BotState(mood="neutral"),
        guild_name="测试群",
        channel_name="general"
    )


def test_sticker_in_travel_context():
    """Test: Travel discussion + sticker message should NOT reply."""
    print("=" * 60)
    print("Test 1: Travel Context + Sticker (Should NOT reply)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    # Context: People discussing travel
    context = create_test_context([
        ("Alice", 50, "我最近想去日本旅游，有什么推荐吗？"),
        ("Bob", 60, "日本的话推荐东京和京都，风景很好！"),
        ("Alice", 30, "听起来不错！我要去看看"),
        ("Charlie", 5, "😂"),  # Just a sticker/emoji
    ])
    
    decision = planner._fallback_decide(context)
    
    print(f"Latest message: '{context.recent_messages[-1].content}'")
    print(f"Decision: {decision.action.value}")
    print(f"Reasoning: {decision.reasoning}")
    print(f"Confidence: {decision.confidence:.1%}")
    
    assert decision.action in [ActionType.NO_REPLY, ActionType.REACT], \
        f"Should NOT reply to just emoji in travel context, got {decision.action.value}"
    
    print("✅ PASS: Correctly ignores emoji-only message\n")


def test_sticker_with_text():
    """Test: Sticker with substantial text SHOULD reply."""
    print("=" * 60)
    print("Test 2: Sticker + Text (Should reply)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    context = create_test_context([
        ("Alice", 50, "我最近想去日本旅游，有什么推荐吗？"),
        ("Bob", 30, "看这个地方，超美的！[图片]"),  # Image with text
    ])
    
    context.recent_messages[-1].has_image = True
    
    decision = planner._fallback_decide(context)
    
    print(f"Latest message: '{context.recent_messages[-1].content}'")
    print(f"Has image: {context.recent_messages[-1].has_image}")
    print(f"Decision: {decision.action.value}")
    print(f"Reasoning: {decision.reasoning}")
    
    assert decision.action == ActionType.REPLY, \
        f"Should reply to image with text, got {decision.action.value}"
    
    print("✅ PASS: Correctly replies to image with context\n")


def test_simple_reactions():
    """Test: Simple reactions should NOT trigger reply."""
    print("=" * 60)
    print("Test 3: Simple Reactions (Should NOT reply)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    simple_messages = [
        "哈哈",
        "好",
        "对",
        "ok",
        "👍",
        "草"
    ]
    
    for msg in simple_messages:
        context = create_test_context([
            ("Alice", 50, "我今天很开心"),
            ("Bob", len(msg), msg),
        ])
        
        decision = planner._fallback_decide(context)
        
        print(f"Message: '{msg}' -> {decision.action.value} ({decision.reasoning})")
        
        assert decision.action == ActionType.NO_REPLY, \
            f"Should NOT reply to simple reaction '{msg}', got {decision.action.value}"
    
    print("✅ PASS: All simple reactions correctly ignored\n")


def test_substantial_content():
    """Test: Substantial content SHOULD trigger reply."""
    print("=" * 60)
    print("Test 4: Substantial Content (Should reply)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    context = create_test_context([
        ("Alice", 20, "今天天气真好"),
        ("Bob", 40, "对啊，我觉得今天适合出去玩，你觉得呢？"),
    ])
    
    decision = planner._fallback_decide(context)
    
    print(f"Latest message: '{context.recent_messages[-1].content}'")
    print(f"Decision: {decision.action.value}")
    print(f"Reasoning: {decision.reasoning}")
    
    assert decision.action == ActionType.REPLY, \
        f"Should reply to substantial content, got {decision.action.value}"
    
    print("✅ PASS: Correctly replies to substantial content\n")


def test_image_only():
    """Test: Image without text should REACT, not reply."""
    print("=" * 60)
    print("Test 5: Image Only (Should react)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    context = create_test_context([
        ("Alice", 50, "我今天拍了很多照片"),
        ("Bob", 0, ""),  # Just image, no text
    ])
    
    context.recent_messages[-1].has_image = True
    
    decision = planner._fallback_decide(context)
    
    print(f"Latest message: Image only")
    print(f"Decision: {decision.action.value}")
    print(f"Reasoning: {decision.reasoning}")
    
    assert decision.action == ActionType.REACT, \
        f"Should react to image only, got {decision.action.value}"
    
    print("✅ PASS: Correctly reacts to image-only message\n")


def test_trigger_keywords():
    """Test: Trigger keywords should always work."""
    print("=" * 60)
    print("Test 6: Trigger Keywords (Should reply)")
    print("=" * 60)
    
    planner = BrainPlanner()
    
    trigger_tests = [
        "菇菇在吗？",
        "舞萌怎么玩",
        "这个是什么",
    ]
    
    for msg in trigger_tests:
        context = create_test_context([
            ("Alice", 20, "最近在聊别的"),
            ("Bob", len(msg), msg),
        ])
        
        decision = planner._fallback_decide(context)
        
        print(f"Message: '{msg}' -> {decision.action.value}")
        
        assert decision.action == ActionType.REPLY, \
            f"Should reply to trigger keyword '{msg}', got {decision.action.value}"
    
    print("✅ PASS: All trigger keywords work correctly\n")


if __name__ == "__main__":
    try:
        test_sticker_in_travel_context()
        test_sticker_with_text()
        test_simple_reactions()
        test_substantial_content()
        test_image_only()
        test_trigger_keywords()
        
        print("=" * 60)
        print("🎉 All message priority tests passed!")
        print("=" * 60)
        print("\nSummary:")
        print("✅ Emoji/stickers in rich context: NO_REPLY or REACT")
        print("✅ Simple reactions: NO_REPLY")
        print("✅ Substantial content: REPLY")
        print("✅ Image only: REACT")
        print("✅ Image + text: REPLY")
        print("✅ Trigger keywords: Always REPLY")
        
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
