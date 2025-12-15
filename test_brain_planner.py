"""Test script for Brain Planner."""

import sys
import asyncio
sys.path.insert(0, 'src')

from datetime import datetime, timedelta
from chat.context.context_builder import (
    ContextBuilder, 
    BotState, 
    MessageContext,
    ConversationContext
)
from chat.brain.planner import BrainPlanner, ActionType

async def test_brain_planner():
    """Test the brain planner with various scenarios."""
    
    print("=" * 70)
    print("Testing Brain Planner")
    print("=" * 70)
    
    # Create planner
    planner = BrainPlanner()
    
    # Test scenarios
    scenarios = [
        {
            "name": "被 @ 提及",
            "messages": [
                ("Alice", "@菇菇 你在吗？", False, False, True),
            ],
            "bot_state": BotState(mood="neutral", bot_focus_count=0),
            "is_mentioned": True,
            "expected": ActionType.REPLY
        },
        {
            "name": "冷却期",
            "messages": [
                ("Bob", "今天天气真好", False, False, False),
            ],
            "bot_state": BotState(mood="neutral", cooldown_count=2),
            "is_mentioned": False,
            "expected": ActionType.NO_REPLY
        },
        {
            "name": "讨论太多",
            "messages": [
                ("Alice", "菇菇最近怎么样", False, False, False),
                ("Bob", "是啊，菇菇好久没说话了", False, False, False),
                ("Charlie", "菇菇在干嘛", False, False, False),
            ],
            "bot_state": BotState(mood="neutral", bot_focus_count=3),
            "is_mentioned": False,
            "expected": ActionType.NO_REPLY
        },
        {
            "name": "触发关键词",
            "messages": [
                ("Alice", "有人玩舞萌吗？", False, False, False),
            ],
            "bot_state": BotState(mood="neutral", bot_focus_count=0),
            "is_mentioned": False,
            "expected": ActionType.REPLY
        },
        {
            "name": "图片分享",
            "messages": [
                ("Bob", "看这张图", True, False, False),
            ],
            "bot_state": BotState(mood="happy", bot_focus_count=0),
            "is_mentioned": False,
            "expected": ActionType.REPLY  # May vary
        },
        {
            "name": "普通闲聊 (无关)",
            "messages": [
                ("Alice", "今天吃什么", False, False, False),
                ("Bob", "随便吧", False, False, False),
            ],
            "bot_state": BotState(mood="neutral", bot_focus_count=0),
            "is_mentioned": False,
            "expected": ActionType.NO_REPLY
        },
    ]
    
    print("\n" + "=" * 70)
    print("Running Test Scenarios")
    print("=" * 70)
    
    results = []
    
    for i, scenario in enumerate(scenarios, 1):
        print(f"\n📋 Scenario {i}: {scenario['name']}")
        print("-" * 70)
        
        # Build context
        now = datetime.now()
        messages = []
        for j, (author, content, has_image, has_link, is_reply) in enumerate(scenario['messages']):
            messages.append(MessageContext(
                author_name=author,
                author_id=100 + j,
                content=content,
                timestamp=now - timedelta(minutes=len(scenario['messages']) - j),
                has_image=has_image,
                has_link=has_link,
                is_reply_to_bot=is_reply
            ))
        
        context = ConversationContext(
            recent_messages=messages,
            bot_state=scenario['bot_state'],
            guild_name="测试服务器",
            channel_name="general"
        )
        
        # Make decision
        try:
            decision = await planner.decide_action(
                context=context,
                is_mentioned=scenario['is_mentioned'],
                fallback_enabled=True  # Always use fallback for consistent testing
            )
            
            # Show decision
            explanation = planner.explain_decision(decision)
            print(explanation)
            
            # Check if matches expected
            match = "✅" if decision.action == scenario['expected'] else "⚠️"
            print(f"\n{match} Expected: {scenario['expected'].value}, Got: {decision.action.value}")
            
            results.append({
                "scenario": scenario['name'],
                "expected": scenario['expected'],
                "got": decision.action,
                "match": decision.action == scenario['expected']
            })
            
        except Exception as e:
            print(f"❌ Error: {e}")
            results.append({
                "scenario": scenario['name'],
                "expected": scenario['expected'],
                "got": None,
                "match": False
            })
    
    # Summary
    print("\n" + "=" * 70)
    print("Test Summary")
    print("=" * 70)
    
    passed = sum(1 for r in results if r['match'])
    total = len(results)
    
    print(f"\nPassed: {passed}/{total}")
    
    for result in results:
        status = "✅" if result['match'] else "❌"
        print(f"{status} {result['scenario']}")
    
    print("\n" + "=" * 70)
    print("✨ Brain Planner test complete!")
    print("\nKey Features Demonstrated:")
    print("  - Quick decisions (@mentions, cooldown, focus)")
    print("  - LLM-based nuanced decisions (when available)")
    print("  - Rule-based fallback (keyword, features)")
    print("  - Confidence scoring")
    print("  - Human-readable explanations")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(test_brain_planner())
