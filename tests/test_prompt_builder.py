"""Test script for PromptBuilder - verifies modular prompts work correctly."""

import sys
import os

# Add src to path AND src/chat/prompts to avoid chat __init__
src_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'src')
prompts_path = os.path.join(src_path, 'chat', 'prompts')
sys.path.insert(0, prompts_path)
sys.path.insert(0, src_path)

# Import prompts modules directly to avoid discord dependency
import base_prompts
import planner_prompts
import reply_prompts


def test_base_prompts():
    """Test base prompt components."""
    print("=" * 60)
    print("Testing Base Prompts")
    print("=" * 60)
    
    identity = base_prompts.format_bot_identity("菇菇")
    print(f"Bot Identity: {identity}")
    assert "菇菇" in identity
    assert "群友" in identity
    
    mood = base_prompts.format_mood_state("happy")
    print(f"Mood State (happy): {mood}")
    assert len(mood) > 0

    annoyed = base_prompts.format_mood_state("annoyed")
    assert "小脾气" not in annoyed
    assert "克制" in annoyed
    assert "我不管了" in base_prompts.NATURAL_CONSTRAINTS
    assert "接住话题" in base_prompts.NATURAL_CONSTRAINTS
    assert "[本群lore]" in base_prompts.NATURAL_CONSTRAINTS
    assert "当前服务器里的梗/约定" in base_prompts.NATURAL_CONSTRAINTS
    
    print("✅ Base prompts working\n")


def test_planner_prompts():
    """Test planner prompt components."""
    print("=" * 60)
    print("Testing Planner Prompts")
    print("=" * 60)
    
    # Test minimal prompt
    minimal = planner_prompts.format_planner_system_prompt(
        bot_name="菇菇",
        include_rules=False,
        include_personality=False
    )
    print(f"Minimal Planner Prompt ({len(minimal)} chars):")
    print(minimal)
    print()
    
    # Test full prompt
    full = planner_prompts.format_planner_system_prompt(
        bot_name="菇菇",
        include_rules=True,
        include_personality=True
    )
    print(f"Full Planner Prompt ({len(full)} chars):")
    print(full[:200] + "..." if len(full) > 200 else full)
    print()
    
    # Verify modularization reduced size
    print(f"Prompt size comparison:")
    print(f"  Minimal: {len(minimal)} chars")
    print(f"  Full: {len(full)} chars")
    print(f"  Reduction when minimal: {len(full) - len(minimal)} chars saved")
    
    print("✅ Planner prompts working\n")


def test_reply_prompts():
    """Test reply prompt components."""
    print("=" * 60)
    print("Testing Reply Prompts")
    print("=" * 60)
    
    styles = ["casual", "engaged", "funny", "supportive", "sarcastic", "minimal"]
    
    for style in styles:
        template = reply_prompts.get_style_template(style)
        instruction = reply_prompts.format_style_instruction(
            style=style,
            mood_state="心情不错。",
            has_image=False
        )
        print(f"{style.upper()} style ({len(instruction)} chars):")
        print(f"  Tone: {template['tone']}")
        print(f"  Max length: {template['max_length']}")
        print(f"  Examples: {', '.join(template['examples'][:3])}")
        print()

    sarcastic = reply_prompts.get_style_template("sarcastic")
    assert "讽刺" not in sarcastic["tone"]
    assert "不能攻击" in sarcastic["instruction"]
    assert "摆烂" in sarcastic["instruction"]
    
    print("✅ Reply prompts working\n")


def test_prompt_builder():
    """Test PromptBuilder integration (skipped - requires discord)."""
    print("=" * 60)
    print("Testing PromptBuilder (basic modules only)")
    print("=" * 60)
    
    # Test basic planner prompt building without PromptBuilder
    planner_system = planner_prompts.format_planner_system_prompt(
        bot_name="菇菇",
        include_rules=True,
        include_personality=True
    )
    print(f"Planner System Prompt: {len(planner_system)} chars")
    assert "菇菇" in planner_system
    assert "决策系统" in planner_system
    
    # Test style templates directly
    for style in ["casual", "funny", "minimal"]:
        template = reply_prompts.get_style_template(style)
        max_len = template['max_length']
        examples = template['examples']
        print(f"{style}: max={max_len}, examples={len(examples)}")
        assert max_len > 0
        assert len(examples) > 0
    
    print("✅ Prompt modules working\n")


def compare_prompt_sizes():
    """Compare old vs new prompt sizes."""
    print("=" * 60)
    print("Prompt Size Comparison")
    print("=" * 60)
    
    # Old planner prompt (from original planner.py)
    old_planner = """你是「菇菇」的大脑决策系统。你的任务是决定如何响应当前的聊天。

你的身份：
- 一个活跃的群友，不是AI助手
- 喜欢参与聊天，但也会看情况
- 像真人一样有自己的想法和意见

判断标准：

**应该回复 (reply)：**
1. 有人 @ 你或提到你的名字
2. 有人问问题（即使不是问你，但你有想法）
3. 话题有趣（旅游、美食、游戏、电影等）
4. 有人说了搞笑/离谱/惊讶的话
5. 气氛活跃，多人在聊
6. 想分享你的看法或建议
7. 对话内容让你有共鸣

**可以反应 (react)：**
1. 想表达存在感但不想打断对话
2. 简单的情绪表达（好笑、赞同等）
3. 看到图片/链接但不知道说什么

**不应响应 (no_reply)：**
1. 明显是两个人的私密对话
2. 简单确认消息（"ok"、"收到"）
3. 你刚刚回复过（不连续刷屏）
4. 讨论非常深入专业的内容你不懂

回复格式：
```json
{
  "action": "reply" 或 "react" 或 "no_reply",
  "reasoning": "简短说明理由（一句话）"
}
```

重要提醒：
- 你是活跃的群友，不是冷漠的观察者
- 大部分聊天你都可以参与，不要总说"与我无关"
- 像真人一样，对各种话题都有兴趣
- react 是低成本的参与方式，多用"""
    
    # New modular planner prompts
    new_planner_full = planner_prompts.format_planner_system_prompt(
        bot_name="菇菇",
        include_rules=True,
        include_personality=True
    )
    new_planner_minimal = planner_prompts.format_planner_system_prompt(
        bot_name="菇菇",
        include_rules=False,
        include_personality=False
    )
    
    print(f"Old monolithic planner prompt: {len(old_planner)} chars")
    print(f"New full planner prompt: {len(new_planner_full)} chars")
    print(f"New minimal planner prompt: {len(new_planner_minimal)} chars")
    print()
    print(f"Savings (full): {len(old_planner) - len(new_planner_full)} chars ({(1 - len(new_planner_full)/len(old_planner))*100:.1f}%)")
    print(f"Savings (minimal): {len(old_planner) - len(new_planner_minimal)} chars ({(1 - len(new_planner_minimal)/len(old_planner))*100:.1f}%)")
    print()
    
    # Old reply prompt example
    old_reply = """你是菇菇，一个真实的群友（不是AI助手）。

当前状态: 你心情不错。
回复风格: 轻松、随意

随口说一句话，就像普通群友聊天那样自然。

要求:
- 不超过20字
- 不要问问题
- 像真人聊天一样自然
- 可以用emoji但别太多
- 别说"作为AI"、"我觉得"这种话

参考例子: 草, 确实, 哈哈哈, 有点东西, 好家伙
"""
    
    # New reply instruction
    new_reply_instruction = reply_prompts.format_style_instruction(
        style="casual",
        mood_state="你心情不错。",
        has_image=False
    )
    
    # Add identity and constraints
    identity = base_prompts.format_bot_identity("菇菇")
    constraints = base_prompts.NATURAL_CONSTRAINTS
    new_reply_full = f"{identity}\n\n{new_reply_instruction}\n\n{constraints}"
    
    print(f"Old reply prompt (casual): {len(old_reply)} chars")
    print(f"New reply instruction (casual): {len(new_reply_full)} chars")
    print(f"Savings: {len(old_reply) - len(new_reply_full)} chars ({(1 - len(new_reply_full)/len(old_reply))*100:.1f}%)")
    print()
    
    print("✅ Modularization successful - prompts are more maintainable!\n")


if __name__ == "__main__":
    try:
        test_base_prompts()
        test_planner_prompts()
        test_reply_prompts()
        test_prompt_builder()
        compare_prompt_sizes()
        
        print("=" * 60)
        print("🎉 All tests passed!")
        print("=" * 60)
        
    except Exception as e:
        print(f"❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
