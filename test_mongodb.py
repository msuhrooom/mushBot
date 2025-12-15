#!/usr/bin/env python3
"""Test MongoDB connection and setup."""

import asyncio
import os
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent / "src"))

from dotenv import load_dotenv
from services.mongodb_manager import MongoDBManager


async def test_mongodb():
    """Test MongoDB connection and basic operations."""
    print("=" * 60)
    print("MongoDB Connection Test")
    print("=" * 60)
    
    # Load environment variables
    load_dotenv()
    mongodb_uri = os.getenv("MONGODB_URI")
    
    if not mongodb_uri:
        print("❌ MONGODB_URI not set in .env file")
        print("   MongoDB features will be disabled")
        print("   Bot will use JSON file storage as fallback")
        return False
    
    print(f"✓ Found MONGODB_URI: {mongodb_uri[:30]}...")
    
    # Initialize MongoDB manager
    print("\n[1] Initializing MongoDB manager...")
    mongo = MongoDBManager(mongodb_uri)
    
    if not mongo.enabled:
        print("❌ MongoDB initialization failed")
        return False
    
    print("✓ MongoDB manager initialized")
    
    # Setup indexes
    print("\n[2] Setting up indexes...")
    try:
        await mongo.setup_indexes()
        print("✓ Indexes created successfully")
    except Exception as e:
        print(f"❌ Failed to create indexes: {e}")
        return False
    
    # Test session operations
    print("\n[3] Testing session operations...")
    test_user_id = 123456789
    
    # Save a test session
    test_session = {
        "messages": [
            {"role": "user", "content": "Hello!"},
            {"role": "assistant", "content": "Hi there!"}
        ]
    }
    
    success = await mongo.save_session(test_user_id, test_session)
    if not success:
        print("❌ Failed to save session")
        return False
    print("✓ Session saved successfully")
    
    # Retrieve the session
    retrieved = await mongo.get_session(test_user_id)
    if not retrieved or "messages" not in retrieved:
        print("❌ Failed to retrieve session")
        return False
    
    if len(retrieved["messages"]) == 2:
        print("✓ Session retrieved successfully")
    else:
        print(f"❌ Session data mismatch: expected 2 messages, got {len(retrieved['messages'])}")
        return False
    
    # Test message history
    print("\n[4] Testing message history...")
    test_guild_id = 987654321
    
    success = await mongo.record_message(
        guild_id=test_guild_id,
        user_id=test_user_id,
        content="Test message",
        has_image=False,
        has_link=True
    )
    
    if not success:
        print("❌ Failed to record message")
        return False
    print("✓ Message recorded successfully")
    
    # Retrieve recent messages
    recent = await mongo.get_recent_messages(test_guild_id, minutes=5)
    if len(recent) > 0:
        print(f"✓ Retrieved {len(recent)} recent message(s)")
    else:
        print("❌ Failed to retrieve recent messages")
        return False
    
    # Test feedback
    print("\n[5] Testing feedback recording...")
    success = await mongo.record_feedback(
        message_id=111222333,
        guild_id=test_guild_id,
        bot_reply="Test reply",
        user_reaction="thumbs_up",
        context="Test context"
    )
    
    if not success:
        print("❌ Failed to record feedback")
        return False
    print("✓ Feedback recorded successfully")
    
    # Test guild stats
    print("\n[6] Testing guild stats...")
    test_stats = {
        "interrupt_success_rate": 0.75,
        "common_keywords": ["test", "hello"],
        "conversation_style": "casual"
    }
    
    success = await mongo.update_guild_stats(test_guild_id, test_stats)
    if not success:
        print("❌ Failed to update guild stats")
        return False
    print("✓ Guild stats updated successfully")
    
    retrieved_stats = await mongo.get_guild_stats(test_guild_id)
    if retrieved_stats and "interrupt_success_rate" in retrieved_stats:
        print("✓ Guild stats retrieved successfully")
    else:
        print("❌ Failed to retrieve guild stats")
        return False
    
    # Test user preferences
    print("\n[7] Testing user preferences...")
    test_prefs = {
        "preferred_topics": ["music", "games"],
        "response_patterns": {"casual": 10, "formal": 2}
    }
    
    success = await mongo.update_user_preference(test_user_id, test_prefs)
    if not success:
        print("❌ Failed to update user preferences")
        return False
    print("✓ User preferences updated successfully")
    
    retrieved_prefs = await mongo.get_user_preference(test_user_id)
    if retrieved_prefs and "preferred_topics" in retrieved_prefs:
        print("✓ User preferences retrieved successfully")
    else:
        print("❌ Failed to retrieve user preferences")
        return False
    
    # Cleanup
    print("\n[8] Cleaning up test data...")
    try:
        await mongo.db.sessions.delete_one({"_id": str(test_user_id)})
        await mongo.db.message_history.delete_many({"guild_id": str(test_guild_id)})
        await mongo.db.feedback.delete_many({"guild_id": str(test_guild_id)})
        await mongo.db.guild_stats.delete_one({"guild_id": str(test_guild_id)})
        await mongo.db.user_preferences.delete_one({"user_id": str(test_user_id)})
        print("✓ Test data cleaned up")
    except Exception as e:
        print(f"⚠ Warning: Failed to clean up test data: {e}")
    
    # Close connection
    await mongo.close()
    
    print("\n" + "=" * 60)
    print("✅ All tests passed! MongoDB is ready to use.")
    print("=" * 60)
    return True


if __name__ == "__main__":
    try:
        result = asyncio.run(test_mongodb())
        sys.exit(0 if result else 1)
    except KeyboardInterrupt:
        print("\n\n⚠ Test interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n❌ Test failed with error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
