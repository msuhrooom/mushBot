# Removed 1v1 Detection Logic

## Problem
The bot was replying **too aggressively** in conversations. The old logic detected "1v1 conversations" and triggered replies 75% of the time, causing the bot to respond to almost every user message in a back-and-forth pattern.

## Example (Before Fix)
```
User: 哈哈哈哈还在重造
User: 还没造好现在
Bot: [PLANNER] no_reply - 对话内容与我无关，且是两人间的简短交流
Bot: (correctly decides not to reply)

User: 菇菇你喜欢吃什么
[TRIGGER] 检测到触发关键词，必定回复
Bot: 蘑菇汤喵！

User: ？？？？？？
[TRIGGER] 检测到一对一对话，75%概率触发回复  ← PROBLEM!
Bot: 蘑菇汤喵（

User: 虎毒不食子啊！
[TRIGGER] 检测到一对一对话，75%概率触发回复  ← PROBLEM!
Bot: 草

User: 接着造。。
[TRIGGER] 检测到一对一对话，75%概率触发回复  ← PROBLEM!
Bot: 那必须的！
```

The bot became **annoying** because it replied to every single message after the first trigger.

## Solution
**Removed the 1v1 detection logic entirely.** Now all interrupt decisions go through the **Brain Planner**, which makes intelligent context-aware decisions using the LLM.

## What Was Removed
```python
# Deleted lines 90-98 in ai_chat.py
# 检查一对一对话（75%概率回复）
if self._is_one_on_one_conversation(guild_id, message):
    if random.random() < 0.75:
        print(f"[TRIGGER] 检测到一对一对话，75%概率触发回复")
        await self._interrupt(message)
        return
    else:
        print(f"[TRIGGER] 检测到一对一对话，但25%概率未触发")
        return

# Deleted method _is_one_on_one_conversation() (lines 269-306)
```

## Decision Flow (After Fix)
```
Message arrives
    ↓
Is it @mention? → YES → Always reply
    ↓ NO
Has trigger keyword? → YES → Always reply
    ↓ NO
Pass to Brain Planner
    ↓
LLM analyzes context
    ↓
Decision: reply / no_reply / react
```

## Benefits
1. **Less aggressive** - Bot won't spam replies in every conversation
2. **More intelligent** - Brain Planner considers:
   - Message relevance
   - Conversation context
   - Recent bot activity
   - Cooldown state
   - Mood state
3. **More human-like** - Doesn't mechanically reply to every message like a chatbot

## What Still Triggers Replies
- **@mentions** - Always replies (with delay)
- **Trigger keywords** - '菇菇', '蘑菇', '舞萌', '吗', '怎么', '什么'
- **Brain Planner decision** - Smart LLM-based decision considering full context

## Next Steps
The bot should now feel more natural. Test it by having normal conversations and seeing if it only interjects when appropriate, rather than replying to everything.
