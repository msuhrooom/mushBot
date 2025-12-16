#!/usr/bin/env python3
"""Test script for enhanced game context search."""

import asyncio
import sys
import os

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from services.mongodb_manager import get_mongodb_manager


async def test_enhanced_search():
    """Test the enhanced search with game contexts."""
    
    # Initialize MongoDB manager
    mongo = get_mongodb_manager()
    await mongo.setup_indexes()
    
    # Initialize knowledge searcher with MongoDB manager
    searcher = KnowledgeSearcher(mongo_manager=mongo)
    
    print("=" * 60)
    print("Testing Enhanced Search with Game Context")
    print("=" * 60)
    
    # Test search term
    test_term = "adx"
    
    print(f"\n🔍 Searching for: {test_term}")
    print("-" * 60)
    
    # Perform search and learning
    knowledge = await searcher.learn_topic(test_term, max_results=3)
    
    if knowledge:
        print("\n✅ Learning succeeded!")
        print(f"📚 Topic: {knowledge.topic}")
        print(f"📝 Summary: {knowledge.summary}")
        print(f"🔗 Sources: {len(knowledge.sources)} sources found")
        for i, source in enumerate(knowledge.sources[:3], 1):
            print(f"   {i}. {source}")
    else:
        print("\n❌ Learning failed!")
    
    # Close connection
    await mongo.close()
    print("\n" + "=" * 60)


if __name__ == "__main__":
    asyncio.run(test_enhanced_search())
