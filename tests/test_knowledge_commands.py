"""Test script for knowledge management commands."""

import asyncio
import os
from datetime import datetime

# Add src to path
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from services.mongodb_manager import get_mongodb_manager
from services.knowledge_router import get_knowledge_router
from services.ai_engine import AIEngine


async def test_game_knowledge():
    """Test game knowledge operations."""
    print("\n=== 测试游戏知识库 ===")
    
    mongo = get_mongodb_manager()
    if not mongo.enabled:
        print("❌ MongoDB未启用，跳过测试")
        return
    
    ai_engine = AIEngine()
    router = get_knowledge_router(mongo, ai_engine)
    
    # 测试添加
    print("\n1. 添加游戏知识...")
    success = await router.add_game_knowledge(
        keyword="test_character",
        topic="测试角色（测试游戏）",
        knowledge="这是一个测试角色，用于验证知识库功能",
        game_type="test_game",
        sources=["test_script"]
    )
    print(f"   添加结果: {'✅ 成功' if success else '❌ 失败'}")
    
    # 测试查询
    print("\n2. 查询游戏知识...")
    cursor = mongo.db.game_knowledge.find({"keyword": "test_character"})
    results = await cursor.to_list(length=10)
    if results:
        print(f"   查询结果: ✅ 找到 {len(results)} 条")
        print(f"   内容: {results[0].get('knowledge', 'N/A')}")
    else:
        print("   查询结果: ❌ 未找到")
    
    # 测试删除
    print("\n3. 删除游戏知识...")
    result = await mongo.db.game_knowledge.delete_one({"keyword": "test_character"})
    print(f"   删除结果: {'✅ 成功' if result.deleted_count > 0 else '❌ 失败'}")


async def test_slang():
    """Test slang operations."""
    print("\n=== 测试网络黑话库 ===")
    
    mongo = get_mongodb_manager()
    if not mongo.enabled:
        print("❌ MongoDB未启用，跳过测试")
        return
    
    ai_engine = AIEngine()
    router = get_knowledge_router(mongo, ai_engine)
    
    # 测试添加
    print("\n1. 添加网络黑话...")
    success = await router.add_slang_to_db(
        keyword="test_slang",
        meaning="这是一个测试黑话，用于验证功能",
        source="test_script"
    )
    print(f"   添加结果: {'✅ 成功' if success else '❌ 失败'}")
    
    # 测试查询
    print("\n2. 查询网络黑话...")
    cursor = mongo.db.internet_slang.find({"keyword": "test_slang"})
    results = await cursor.to_list(length=10)
    if results:
        print(f"   查询结果: ✅ 找到 {len(results)} 条")
        print(f"   含义: {results[0].get('meaning', 'N/A')}")
    else:
        print("   查询结果: ❌ 未找到")
    
    # 测试删除
    print("\n3. 删除网络黑话...")
    result = await mongo.db.internet_slang.delete_one({"keyword": "test_slang"})
    print(f"   删除结果: {'✅ 成功' if result.deleted_count > 0 else '❌ 失败'}")


async def test_stats():
    """Test knowledge base statistics."""
    print("\n=== 测试知识库统计 ===")
    
    mongo = get_mongodb_manager()
    if not mongo.enabled:
        print("❌ MongoDB未启用，跳过测试")
        return
    
    print("\n1. 获取统计信息...")
    game_count = await mongo.db.game_knowledge.count_documents({})
    slang_count = await mongo.db.internet_slang.count_documents({})
    memory_count = await mongo.db.user_memories.count_documents({})
    
    print(f"   🎮 游戏知识: {game_count} 条")
    print(f"   💬 网络黑话: {slang_count} 条")
    print(f"   🧠 用户记忆: {memory_count} 条")
    
    # 获取游戏类型
    print("\n2. 获取游戏类型...")
    game_types = await mongo.db.game_knowledge.distinct("game_type")
    if game_types:
        print(f"   游戏类型数量: {len(game_types)}")
        print(f"   游戏类型: {', '.join(game_types[:5])}" + ("..." if len(game_types) > 5 else ""))
    else:
        print("   暂无游戏知识")
    
    # 获取热门黑话
    print("\n3. 获取热门黑话...")
    pipeline = [
        {"$sort": {"use_count": -1}},
        {"$limit": 5}
    ]
    top_slang = await mongo.db.internet_slang.aggregate(pipeline).to_list(length=5)
    if top_slang:
        print(f"   热门黑话:")
        for idx, sl in enumerate(top_slang, 1):
            print(f"   {idx}. {sl.get('keyword', 'N/A')}: {sl.get('use_count', 0)} 次")
    else:
        print("   暂无黑话数据")


async def main():
    """Main test function."""
    print("=" * 50)
    print("知识库管理命令测试")
    print(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 50)
    
    mongo = get_mongodb_manager()
    if not mongo.enabled:
        print("\n❌ MongoDB未启用")
        print("请设置环境变量 MONGODB_URI 并确保MongoDB服务正在运行")
        return
    
    print("\n✅ MongoDB已连接")
    
    try:
        # 运行测试
        await test_game_knowledge()
        await test_slang()
        await test_stats()
        
        print("\n" + "=" * 50)
        print("✅ 所有测试完成")
        print("=" * 50)
        
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
    
    finally:
        # 关闭连接
        if mongo.enabled:
            await mongo.close()
            print("\n✅ MongoDB连接已关闭")


if __name__ == "__main__":
    asyncio.run(main())
