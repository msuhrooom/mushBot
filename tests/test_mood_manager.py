"""Test script for Mood Manager."""

import sys
import asyncio
import time
sys.path.insert(0, 'src')

from chat.mood.mood_manager import MoodManager, Mood

async def test_mood_manager():
    """Test the mood manager with various scenarios."""
    
    print("=" * 70)
    print("Testing Mood Manager")
    print("=" * 70)
    
    # Create mood manager
    mood_mgr = MoodManager()
    await mood_mgr.start()
    
    guild_id = 12345  # Test guild
    
    print("\n📋 Test 1: Initial State")
    print("-" * 70)
    state = mood_mgr.get_mood_state(guild_id)
    print(f"Mood: {state.get_mood_description()} {state.get_mood_emoji()}")
    print(f"Value: {state.mood_value:.1f}, Energy: {state.energy:.1f}")
    
    print("\n📋 Test 2: Positive Interactions")
    print("-" * 70)
    for i in range(3):
        sentiment = mood_mgr.analyze_message_sentiment("哈哈太好了！")
        mood_mgr.update_mood(guild_id, sentiment, is_mention=True)
        state = mood_mgr.get_mood_state(guild_id)
        print(f"After positive msg {i+1}: {state.get_mood_description()} {state.get_mood_emoji()} "
              f"(value={state.mood_value:.1f}, energy={state.energy:.1f})")
    
    print("\n📋 Test 3: Compliment (→ Shy)")
    print("-" * 70)
    mood_mgr.update_mood(guild_id, 0.5, is_compliment=True)
    state = mood_mgr.get_mood_state(guild_id)
    print(f"After compliment: {state.get_mood_description()} {state.get_mood_emoji()} "
          f"(value={state.mood_value:.1f}, energy={state.energy:.1f})")
    
    print("\n📋 Test 4: Energy Drain (Bot Replies)")
    print("-" * 70)
    for i in range(15):
        mood_mgr.apply_bot_reply_cost(guild_id)
        state = mood_mgr.get_mood_state(guild_id)
        if i % 5 == 4:  # Every 5 replies
            print(f"After {i+1} replies: {state.get_mood_description()} {state.get_mood_emoji()} "
                  f"(energy={state.energy:.1f})")
    
    print("\n📋 Test 5: Negative Interactions")
    print("-" * 70)
    # Reset to neutral first
    state = mood_mgr.get_mood_state(guild_id)
    state.mood_value = 0
    state.energy = 100
    
    for i in range(3):
        sentiment = mood_mgr.analyze_message_sentiment("烦死了真的")
        mood_mgr.update_mood(guild_id, sentiment)
        state = mood_mgr.get_mood_state(guild_id)
        print(f"After negative msg {i+1}: {state.get_mood_description()} {state.get_mood_emoji()} "
              f"(value={state.mood_value:.1f})")
    
    print("\n📋 Test 6: Sentiment Analysis")
    print("-" * 70)
    test_messages = [
        ("哈哈哈太好笑了！", "positive"),
        ("好棒啊喜欢", "positive"),
        ("无聊死了", "negative"),
        ("真烦讨厌", "negative"),
        ("今天天气不错", "neutral"),
    ]
    
    for msg, expected in test_messages:
        sentiment = mood_mgr.analyze_message_sentiment(msg)
        emoji = "😊" if sentiment > 0 else "😒" if sentiment < 0 else "😐"
        print(f"'{msg}' → {sentiment:+.2f} {emoji} (expected: {expected})")
    
    print("\n📋 Test 7: Mood Influence on Reply")
    print("-" * 70)
    mood_states = [Mood.NEUTRAL, Mood.HAPPY, Mood.EXCITED, Mood.TIRED, Mood.ANNOYED, Mood.SHY]
    
    for mood in mood_states:
        state = mood_mgr.get_mood_state(guild_id)
        state.current_mood = mood
        influence = mood_mgr.get_mood_influence_on_reply(guild_id)
        print(f"{mood.value:8s} {state.get_mood_emoji()}: {influence}")
    
    print("\n📋 Test 8: Mood Decay (Simulated)")
    print("-" * 70)
    # Set to excited
    state = mood_mgr.get_mood_state(guild_id)
    state.mood_value = 60
    state.current_mood = Mood.EXCITED
    print(f"Initial: {state.get_mood_description()} (value={state.mood_value:.1f})")
    
    # Simulate decay
    for i in range(3):
        mood_mgr._apply_decay()
        state = mood_mgr.get_mood_state(guild_id)
        print(f"After decay {i+1}: {state.get_mood_description()} (value={state.mood_value:.1f})")
        await asyncio.sleep(0.1)  # Small delay
    
    # Cleanup
    await mood_mgr.stop()
    
    print("\n" + "=" * 70)
    print("✨ Mood Manager test complete!")
    print("\nKey Features Demonstrated:")
    print("  - Mood states (neutral, happy, excited, tired, annoyed, shy)")
    print("  - Sentiment analysis")
    print("  - Energy system")
    print("  - Mood decay over time")
    print("  - Mood influence on replies")
    print("  - Compliment detection")
    print("=" * 70)


def test_negative_mood_is_softened():
    mood_mgr = MoodManager()
    guild_id = 999

    for _ in range(3):
        sentiment = mood_mgr.analyze_message_sentiment("烦死了真的")
        mood_mgr.update_mood(guild_id, sentiment)

    state = mood_mgr.get_mood_state(guild_id)
    assert state.current_mood != Mood.ANNOYED
    assert state.mood_value > mood_mgr.ANNOYED_THRESHOLD

    state.mood_value = 0
    state.energy = 100
    for _ in range(4):
        sentiment = mood_mgr.analyze_message_sentiment("滚，垃圾")
        mood_mgr.update_mood(guild_id, sentiment)

    state = mood_mgr.get_mood_state(guild_id)
    assert state.current_mood == Mood.ANNOYED

    influence = mood_mgr.get_mood_influence_on_reply(guild_id)
    assert "小脾气" not in influence
    assert "讽刺" not in influence
    assert "不管" not in influence
    assert "不能拒绝" in influence


if __name__ == "__main__":
    test_negative_mood_is_softened()
    asyncio.run(test_mood_manager())
