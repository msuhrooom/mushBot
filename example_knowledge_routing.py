"""Knowledge Routing Example - 演示如何使用知识路由器."""

import asyncio
import logging

# 设置日志
logging.basicConfig(level=logging.INFO)


async def example_usage():
    """示例: 处理 '我鸟白系了' 这个查询."""
    
    # 1. 初始化组件 (假设已有的实例)
    from src.services.mongodb_manager import get_mongodb_manager
    from src.services.knowledge_router import get_knowledge_router
    # from src.services.ai_engine import get_ai_engine  # 你的 AI 引擎
    
    mongo = get_mongodb_manager()
    # ai_engine = get_ai_engine()  # 需要实现
    
    # 模拟 AI 引擎
    class MockAIEngine:
        async def simple_chat(self, prompt, temperature=0.7, max_tokens=500):
            # 模拟 LLM 响应
            if "知识路由器" in prompt:
                return """{
                    "domain": "slang",
                    "confidence": 0.9,
                    "reasoning": "鸟白系 是网络黑话",
                    "should_search_web": true,
                    "search_query": "鸟白系 是什么意思"
                }"""
            elif "知识库管理员" in prompt:
                return """{
                    "should_add": true,
                    "reason": "新黑话，值得收录",
                    "deduplicated_content": "鸟白系: 表示理解或了解"
                }"""
            return "{}"
    
    ai_engine = MockAIEngine()
    router = get_knowledge_router(mongo, ai_engine)
    
    # ============ 完整流程 ============
    
    print("\n" + "="*60)
    print("查询: '我鸟白系了'")
    print("="*60)
    
    user_query = "我鸟白系了"
    user_id = 123456
    
    # 第一阶段: 路由决策 (只用元数据，不加载整个知识库)
    print("\n[阶段1] 路由决策...")
    decision = await router.route_query(user_query, user_id)
    
    print(f"✓ 领域: {decision.domain.value}")
    print(f"✓ 置信度: {decision.confidence}")
    print(f"✓ 理由: {decision.reasoning}")
    print(f"✓ 需要联网: {decision.should_search_web}")
    
    # 如果需要联网搜索
    web_result = None
    if decision.should_search_web:
        print(f"\n[阶段2] 联网搜索: {decision.search_query}")
        # 模拟搜索结果
        web_result = "鸟白系 = 我了解了 / 我理解了 (来自 B站弹幕文化)"
        print(f"✓ 搜索结果: {web_result}")
    
    # 第三阶段: 加载对应领域的知识库 (只加载这一个领域)
    print(f"\n[阶段3] 加载 {decision.domain.value} 知识库...")
    existing_knowledge = await router.load_domain_knowledge(
        domain=decision.domain,
        user_id=user_id,
        query=user_query
    )
    print(f"✓ 现有知识:\n{existing_knowledge}")
    
    # 第四阶段: LLM2 决定是否添加到知识库
    if web_result:
        print("\n[阶段4] 决定是否添加到知识库...")
        add_decision = await router.should_add_to_knowledge(
            domain=decision.domain,
            new_content=web_result,
            existing_knowledge=existing_knowledge
        )
        
        print(f"✓ 是否添加: {add_decision['should_add']}")
        print(f"✓ 理由: {add_decision['reason']}")
        
        if add_decision['should_add']:
            # 添加到数据库
            print("\n[阶段5] 添加到数据库...")
            success = await router.add_slang_to_db(
                keyword="鸟白系",
                meaning="表示理解或了解 (来自 B站弹幕文化)",
                source="web_search"
            )
            print(f"✓ 添加{'成功' if success else '失败'}")
    
    print("\n" + "="*60)
    print("处理完成!")
    print("="*60)


async def example_comparison():
    """对比传统方法和路由方法的 token 消耗."""
    
    print("\n" + "="*60)
    print("Token 消耗对比")
    print("="*60)
    
    # 假设知识库大小
    game_kb_size = 5000  # 游戏知识库: 5000 tokens
    slang_kb_size = 3000  # 黑话库: 3000 tokens
    personal_kb_size = 2000  # 个人记忆: 2000 tokens
    
    total_kb_size = game_kb_size + slang_kb_size + personal_kb_size
    
    print(f"\n知识库总大小: {total_kb_size} tokens")
    print(f"  - 游戏知识: {game_kb_size} tokens")
    print(f"  - 网络黑话: {slang_kb_size} tokens")
    print(f"  - 个人记忆: {personal_kb_size} tokens")
    
    # 传统方法: 一次性加载所有知识库
    print(f"\n【传统方法】")
    print(f"每次查询消耗: {total_kb_size} tokens (加载全部)")
    
    # 路由方法: 只加载相关领域
    print(f"\n【路由方法】")
    llm1_cost = 200  # LLM1 路由决策
    relevant_kb = slang_kb_size  # 只加载黑话库
    llm2_cost = 300  # LLM2 去重决策
    total_routed = llm1_cost + relevant_kb + llm2_cost
    
    print(f"LLM1 (路由): {llm1_cost} tokens")
    print(f"加载相关知识库: {relevant_kb} tokens (只加载黑话库)")
    print(f"LLM2 (去重): {llm2_cost} tokens")
    print(f"总计: {total_routed} tokens")
    
    savings = total_kb_size - total_routed
    savings_pct = (savings / total_kb_size) * 100
    
    print(f"\n💰 节省: {savings} tokens ({savings_pct:.1f}%)")


async def example_multiple_queries():
    """多个查询示例."""
    
    queries = [
        ("我鸟白系了", "slang"),
        ("maimai 怎么推分", "game"),
        ("你记得我喜欢什么歌吗", "personal"),
        ("今天天气怎么样", "general")
    ]
    
    print("\n" + "="*60)
    print("多查询路由测试")
    print("="*60)
    
    for query, expected_domain in queries:
        print(f"\n查询: '{query}'")
        print(f"  预期领域: {expected_domain}")
        print(f"  → 只加载 {expected_domain} 知识库")


if __name__ == "__main__":
    print("\n🚀 知识路由器示例\n")
    
    # 运行示例
    asyncio.run(example_usage())
    asyncio.run(example_comparison())
    asyncio.run(example_multiple_queries())
