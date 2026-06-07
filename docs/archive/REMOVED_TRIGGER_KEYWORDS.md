# 🧠 Removed Trigger Keywords - Full LLM Control

## What Changed

**Removed the "must-reply" trigger keywords** and gave full decision-making power to the Brain Planner LLM. The bot is now smarter and more natural.

---

## Before (Old System)

```python
# Hard-coded trigger keywords that FORCED replies
TRIGGER_KEYWORDS = ['菇菇', '蘑菇', '舞萌', '吗', '怎么', '什么']

# Flow:
Message: "菇菇你在吗？"
    ↓
Check trigger keywords → FOUND "菇菇"
    ↓
FORCE REPLY (bypass Brain Planner)
    ↓
Bot replies
```

**Problem:**
- Keywords like "什么"、"怎么" are too common
- Bypassed intelligent decision-making
- Bot replied even when it shouldn't (e.g. in private conversations)
- Made bot feel robotic and predictable

---

## After (New System)

```python
# No trigger keywords!
# Everything goes through Brain Planner

# Flow:
Message: "菇菇你在吗？"
    ↓
Brain Planner analyzes context:
  - Content mentions bot name
  - Asking a question
  - Direct address
    ↓
LLM decides: REPLY (with reasoning)
    ↓
Bot replies
```

**Benefits:**
- ✅ LLM considers full context, not just keywords
- ✅ Won't reply to "什么" in random conversations
- ✅ Understands when "菇菇" is part of unrelated chat
- ✅ More natural decision-making
- ✅ Can choose REACT instead of REPLY

---

## Decision Flow Now

```
Message arrives
    ↓
Is @mention? → YES → Brain Planner (high priority)
    ↓ NO
Has enough context (≥2 messages)?
    ↓ YES
Brain Planner analyzes:
    - Message content
    - Conversation context
    - Bot mood & state
    - Recent activity
    ↓
Decision: REPLY / REACT / NO_REPLY
    ↓
Execute action
```

---

## Example Scenarios

### Scenario 1: Bot Name Mentioned
**Before:**
```
User A: 今天天气怎么样？
Bot: [TRIGGER] 检测到触发关键词，必定回复
Bot: 还不错啊
```
(Bot replies to unrelated conversation with "怎么")

**After:**
```
User A: 今天天气怎么样？
Bot: [PLANNER] no_reply - 两人对话，与我无关
```
(Bot correctly stays silent)

### Scenario 2: Actually About Bot
**Before:**
```
User: 菇菇你喜欢什么？
Bot: [TRIGGER] 检测到触发关键词，必定回复
Bot: 蘑菇汤！
```

**After:**
```
User: 菇菇你喜欢什么？
Bot: [PLANNER] reply - 被直接提问，需要回复
Bot: [THINKING] 思考 3.2秒...
Bot: 蘑菇汤喵！
```
(Same result, but with intelligent reasoning)

### Scenario 3: Mentioned in Passing
**Before:**
```
User A: 昨天菇菇回复我了
User B: 是吗
Bot: [TRIGGER] 检测到触发关键词，必定回复
Bot: 什么？
```
(Awkwardly interrupts private conversation)

**After:**
```
User A: 昨天菇菇回复我了
User B: 是吗
Bot: [PLANNER] no_reply - 两人在讨论我，但不是跟我说话
```
(Smart enough to stay silent)

### Scenario 4: Question But Unrelated
**Before:**
```
User A: 你觉得怎么样？
User B: 我也不知道
Bot: [TRIGGER] 检测到"怎么"，必定回复
Bot: 还行吧
```
(Interrupts private conversation)

**After:**
```
User A: 你觉得怎么样？
User B: 我也不知道
Bot: [PLANNER] no_reply - 问题不是针对我的
```
(Correctly stays silent)

---

## What's Still Forced?

**Only @mentions are forced** - but even those go through Brain Planner:

```python
if self.bot.user in message.mentions:
    await self._handle_mention(message)  # Special handler for @
    return
```

This makes sense because being @mentioned is a clear signal that someone wants your attention.

---

## Brain Planner System Prompt

The LLM now handles all decisions with this guidance:

```
**必须回复 (reply)：**
1. 有人明确 @ 你
2. 有人直接问你问题
3. 话题与你相关（提到"菇菇"、"蘑菇"、"舞萌"等）
4. 你被邀请参与某事

**可以回复 (reply)：**
1. 有人说了很搞笑或很离谱的话，你想评论
2. 对话出现了你感兴趣的话题
3. 气氛很活跃，你想参与讨论

**应该反应 (react)：**
1. 群友分享了有趣的图片/链接，但不需要说话
2. 想表示赞同/认可，但不需要说话
3. 看到了有趣的内容，想表达存在感但不打断对话

**不应响应 (no_reply)：**
1. 群友在私聊/两人对话中
2. 话题与你无关
3. 简单的确认消息
4. 你刚回复过
```

---

## Technical Changes

**Removed:**
- Line 46: `self.TRIGGER_KEYWORDS` list
- Lines 92-96: Trigger keyword check before Brain Planner
- Lines 256-262: `_has_trigger_keyword()` method

**Updated:**
- Brain Planner now gets mood state for better decisions
- All non-mention messages go through Brain Planner
- No forced replies except @mentions

---

## Testing

Run the bot and watch the logs:

```bash
./run.sh

# Before (with trigger keywords):
[MSG] User: 今天怎么样？
[TRIGGER] 检测到触发关键词，必定回复

# After (Brain Planner decides):
[MSG] User: 今天怎么样？
[PLANNER] no_reply - 问题不是针对我的
```

Try:
1. Saying "怎么" in random conversations → Bot should stay silent
2. Saying "菇菇" when not talking to bot → Bot stays silent
3. Actually asking bot something → Bot replies intelligently

---

## Benefits Summary

✅ **Smarter decisions** - Context-aware, not keyword-based  
✅ **Less interruptions** - Won't jump into unrelated conversations  
✅ **More natural** - Acts like real human who understands context  
✅ **Can react instead** - Might add emoji reaction instead of text  
✅ **Fewer false positives** - No more replying to common words like "什么"

---

**Status:** ✅ Trigger Keywords Removed  
**Control:** 100% LLM-based decision making (except @mentions)  
**Test:** Watch how bot only replies when it actually makes sense!
