"""Context-Aware Knowledge Routing Example - 带上下文的知识路由示例."""

import asyncio
import logging

logging.basicConfig(level=logging.INFO)


async def example_with_context():
    """示例: 带上下文的 "真结局" 查询."""
    
    print("\n" + "="*70)
    print("场景: 用户在讨论 Hades 2 游戏进度")
    print("="*70)
    
    # 模拟对话上下文
    conversation_context = """
[之前的消息]
用户A: 你们打到哪了
用户B: 我还在第一章卡着呢
当前用户: 已经通了快十次了感觉明天就能打到真结局了啊！
"""
    
    current_query = "已经通了快十次了感觉明天就能打到真结局了啊！"
    
    # 模拟 AI 响应
    class MockAIEngine:
        async def simple_chat(self, prompt, temperature=0.7, max_tokens=500):
            if "陌生词" in prompt and "对话上下文" in prompt:
                # LLM 1.1 - 检测陌生词 (带上下文)
                return """{
                    "has_unknown_terms": true,
                    "unknown_terms": ["真结局"],
                    "reasoning": "结合'通了快十次'的上下文，这是在讨论游戏进度，'真结局'是游戏术语",
                    "context_topic": "game",
                    "search_hints": {
                        "真结局": "hades2 真结局 攻略"
                    }
                }"""
            elif "知识路由器" in prompt:
                # LLM 1.2 - 路由
                return """{
                    "domain": "game",
                    "sub_category": "hades2",
                    "confidence": 0.95,
                    "reasoning": "明确的游戏讨论，hades2 的真结局"
                }"""
            return "{}"
    
    ai_engine = MockAIEngine()
    
    # 阶段 1.1: 检测陌生词 (带上下文)
    print("\n[阶段 1.1] 检测陌生词 (分析上下文)...")
    print(f"上下文:\n{conversation_context}")
    print(f"当前查询: {current_query}")
    
    detection_result = {
        "has_unknown_terms": True,
        "unknown_terms": ["真结局"],
        "reasoning": "结合'通了快十次'的上下文，这是在讨论游戏进度",
        "context_topic": "game",
        "search_hints": {
            "真结局": "hades2 真结局 攻略"
        }
    }
    
    print(f"\n✓ 检测结果:")
    print(f"  - 陌生词: {detection_result['unknown_terms']}")
    print(f"  - 话题领域: {detection_result['context_topic']}")
    print(f"  - 理由: {detection_result['reasoning']}")
    print(f"  - 搜索提示: {detection_result['search_hints']}")
    
    # 对比: 没有上下文的搜索
    print("\n❌ 错误方式 (无上下文):")
    print(f"  搜索词: '真结局'")
    print(f"  结果: 巴西选举相关内容 (完全不相关!)")
    
    print("\n✅ 正确方式 (有上下文):")
    print(f"  搜索词: '{detection_result['search_hints']['真结局']}'")
    print(f"  结果: Hades 2 真结局攻略、条件、剧情等")
    
    # 阶段 2: 联网搜索 (使用带上下文的搜索词)
    print("\n[阶段 2] 联网搜索...")
    search_results = {
        "真结局": "Hades 2 真结局需要完成所有主线任务并解锁隐藏BOSS，"
                 "通关次数通常需要10次以上，每次通关会解锁新的剧情..."
    }
    print(f"✓ 搜索结果: {search_results['真结局'][:50]}...")
    
    # 阶段 3: 路由到具体游戏子分类
    print("\n[阶段 3] 领域路由...")
    routing = {
        "domain": "game",
        "sub_category": "hades2",
        "confidence": 0.95,
        "reasoning": "明确讨论 Hades 2 的游戏进度"
    }
    print(f"✓ 领域: {routing['domain']}")
    print(f"✓ 子分类: {routing['sub_category']}")
    print(f"✓ 置信度: {routing['confidence']}")
    
    # 阶段 4: 只加载 hades2 游戏知识
    print("\n[阶段 4] 加载知识库...")
    print(f"✓ 只加载: game_knowledge (game_type='hades2')")
    print(f"✗ 不加载: maimai, arcaea, slang, personal...")
    
    print("\n" + "="*70)
    print("优势: 搜索精准 + 知识库按需加载")
    print("="*70)


async def example_comparison():
    """对比有无上下文的差异."""
    
    print("\n" + "="*70)
    print("对比: 有无上下文的搜索质量")
    print("="*70)
    
    examples = [
        {
            "query": "真结局",
            "context": "用户讨论游戏 Hades 2",
            "without_context": "真结局",
            "with_context": "hades2 真结局 攻略",
            "result_quality": {
                "without": "❌ 巴西选举相关 (0% 相关)",
                "with": "✅ Hades 2 游戏攻略 (100% 相关)"
            }
        },
        {
            "query": "鸟白系",
            "context": "用户在发弹幕",
            "without_context": "鸟白系",
            "with_context": "鸟白系 B站弹幕 黑话",
            "result_quality": {
                "without": "⚠️ 混杂结果 (50% 相关)",
                "with": "✅ B站弹幕文化解释 (100% 相关)"
            }
        },
        {
            "query": "推分技巧",
            "context": "之前提到 maimai",
            "without_context": "推分技巧",
            "with_context": "maimai 推分技巧",
            "result_quality": {
                "without": "⚠️ 各种游戏推分 (不精确)",
                "with": "✅ maimai 专属推分技巧 (精确)"
            }
        }
    ]
    
    for i, ex in enumerate(examples, 1):
        print(f"\n【案例 {i}】")
        print(f"查询: \"{ex['query']}\"")
        print(f"上下文: {ex['context']}")
        print(f"\n  无上下文搜索: '{ex['without_context']}'")
        print(f"    → {ex['result_quality']['without']}")
        print(f"\n  有上下文搜索: '{ex['with_context']}'")
        print(f"    → {ex['result_quality']['with']}")


async def example_token_savings():
    """展示 token 节省."""
    
    print("\n" + "="*70)
    print("Token 消耗分析")
    print("="*70)
    
    # 假设知识库规模
    kb_sizes = {
        "game_hades2": 500,
        "game_maimai": 2000,
        "game_arcaea": 1500,
        "game_other": 1000,
        "slang": 3000,
        "personal": 2000,
    }
    
    total_kb = sum(kb_sizes.values())
    
    print(f"\n知识库总大小: {total_kb} tokens")
    for name, size in kb_sizes.items():
        print(f"  - {name}: {size} tokens")
    
    print(f"\n【方案对比】")
    
    # 传统方案
    print(f"\n1. 传统方案 (无路由):")
    print(f"   每次加载: {total_kb} tokens")
    
    # 路由方案 (无上下文)
    print(f"\n2. 路由方案 (无上下文):")
    print(f"   LLM 1.1 检测: 150 tokens")
    print(f"   搜索质量: 差 (搜到不相关内容)")
    print(f"   LLM 1.2 路由: 200 tokens")
    print(f"   加载知识库: {kb_sizes['game_hades2']} tokens (但搜索结果不准)")
    print(f"   总计: ~850 tokens (但结果不准确)")
    
    # 路由方案 (有上下文)
    print(f"\n3. 路由方案 (有上下文) ⭐ 推荐:")
    print(f"   LLM 1.1 检测 (含上下文): 200 tokens")
    print(f"   搜索质量: 优 (精准搜索)")
    print(f"   LLM 1.2 路由: 200 tokens")
    print(f"   加载知识库: {kb_sizes['game_hades2']} tokens")
    print(f"   LLM 2 去重: 200 tokens")
    print(f"   总计: ~1100 tokens")
    
    savings = total_kb - 1100
    savings_pct = (savings / total_kb) * 100
    
    print(f"\n💰 节省: {savings} tokens ({savings_pct:.1f}%)")
    print(f"✅ 搜索质量: 显著提升")
    print(f"✅ 知识库加载: 精准")


if __name__ == "__main__":
    print("\n🎯 带上下文的知识路由示例\n")
    
    asyncio.run(example_with_context())
    asyncio.run(example_comparison())
    asyncio.run(example_token_savings())
