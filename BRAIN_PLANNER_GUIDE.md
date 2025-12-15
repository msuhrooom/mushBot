## 🧠 Brain Planner Complete!

The **Brain Planner** is mushBot's decision-making system. Instead of random probability, it now **thinks** before responding - just like a human!

### What It Does

The Brain Planner analyzes:
- 📊 **Conversation flow** - What's being discussed?
- 🤖 **Bot state** - Mood, cooldown, how much focus?
- 👥 **Interaction patterns** - One-on-one? Group chat?
- 💬 **Message features** - Images, links, @mentions?

Then decides:
- 💬 **REPLY** - Generate and send a response
- 🤐 **NO_REPLY** - Stay silent and observe

### Two-Tier Decision System

#### 1. Quick Decisions (Rule-Based)
Fast, deterministic decisions for obvious cases:

```python
✅ REPLY if:
- Bot is @mentioned
- Trigger keywords detected ("菇菇", "舞萌", "吗", etc.)

❌ NO_REPLY if:
- In cooldown period
- Bot mentioned too much recently (focus_count >= 3)
```

#### 2. Smart Decisions (LLM-Based)
For nuanced cases, uses LLM to analyze:

```python
Context → LLM Planner → Decision + Reasoning

Example:
Input: "Alice: 看这个链接 https://..."
Decision: REPLY
Reasoning: "有链接分享，可以评价"
Confidence: 65%
```

### Decision Flow

```
Message arrives
    ↓
[@mentioned?] → YES → REPLY ✅
    ↓ NO
[Cooldown?] → YES → NO_REPLY ❌
    ↓ NO
[Focus too high?] → YES → NO_REPLY ❌
    ↓ NO
[Trigger keyword?] → YES → REPLY ✅
    ↓ NO
[Enough messages?] → NO → NO_REPLY ❌
    ↓ YES
    
🧠 Brain Planner Analysis
    ↓
[LLM Decision] or [Fallback Rules]
    ↓
REPLY / NO_REPLY + Reasoning
```

### Integration

Now integrated into `ai_chat.py`:

```python
# Build rich context
conv_context = self.context_builder.build_from_message_data(...)

# Let brain planner decide
decision = await self.brain_planner.decide_action(
    context=conv_context,
    is_mentioned=False,
    fallback_enabled=True
)

# Log decision
print(f"[PLANNER] {decision.action.value} - {decision.reasoning}")

# Only interrupt if planner says so
if decision.should_reply():
    await self._interrupt(message)
```

### Example Decisions

#### Scenario 1: Direct @Mention
```
Message: "@菇菇 你在吗？"
Decision: 💬 REPLY
Reasoning: "被 @ 了，必须回复"
Confidence: 100%
```

#### Scenario 2: Cooldown Period
```
Message: "今天天气真好"
Bot State: cooldown=2
Decision: 🤐 NO_REPLY
Reasoning: "冷却中 (还剩 2 次)"
Confidence: 100%
```

#### Scenario 3: Trigger Keyword
```
Message: "有人玩舞萌吗？"
Decision: 💬 REPLY
Reasoning: "检测到触发关键词"
Confidence: 70%
```

#### Scenario 4: Image Share (LLM Decision)
```
Message: "看这张图" [image attached]
Context: 5 recent messages, mood=happy
Decision: 💬 REPLY (from LLM)
Reasoning: "群友分享图片，可以随口评价"
Confidence: 65%
```

#### Scenario 5: Unrelated Chat
```
Message: "今天吃什么"
Previous: "随便吧"
Decision: 🤐 NO_REPLY
Reasoning: "话题与我无关，不插入别人对话"
Confidence: 80%
```

### Testing

Run the test script:
```bash
python test_brain_planner.py
```

This tests 6 scenarios:
- ✅ @mentions
- ✅ Cooldown periods
- ✅ Focus limits
- ✅ Trigger keywords
- ✅ Image shares
- ✅ Unrelated chats

### Before vs After

#### Before (Random Probability):
```python
chance = 0.20  # base
if has_image: chance += 0.10
if has_link: chance += 0.10
# ...
if random.random() < chance:
    reply()
```

**Problems:**
- ❌ No context awareness
- ❌ Can't explain decisions
- ❌ Purely statistical
- ❌ No learning

#### After (Brain Planner):
```python
decision = await planner.decide_action(context)
print(f"Decision: {decision.reasoning}")
if decision.should_reply():
    reply()
```

**Benefits:**
- ✅ Context-aware
- ✅ Explains reasoning
- ✅ LLM-powered intelligence
- ✅ Fallback for reliability

### Key Features

| Feature | Description | Status |
|---------|-------------|--------|
| Quick decisions | Fast rules for obvious cases | ✅ Built |
| LLM decisions | Smart analysis for nuanced cases | ✅ Built |
| Fallback logic | Rule-based backup if LLM unavailable | ✅ Built |
| Confidence scoring | 0-100% confidence in decision | ✅ Built |
| Reasoning output | Human-readable explanations | ✅ Built |
| Context integration | Uses Context Builder data | ✅ Built |

### Configuration

The planner uses these decision criteria (in `planner_system_prompt`):

**Must Reply:**
1. Someone @mentions the bot
2. Direct question to bot
3. Topic relates to bot ("菇菇", "蘑菇", "舞萌")
4. Bot invited to participate

**May Reply:**
1. Interesting image/link shared
2. Funny or unusual message
3. Interesting topic
4. Active atmosphere

**Should Not Reply:**
1. Private 1-on-1 between others
2. Unrelated topic
3. Simple confirmations ("ok", "收到")
4. Bot just replied recently
5. Bot mentioned too much (focus >= 3)
6. In cooldown period

### Customization

You can tune the planner by:

1. **Adjust quick decision thresholds:**
```python
# In ai_chat.py
if context.bot_state.bot_focus_count >= 5:  # Change from 3 to 5
    return NO_REPLY
```

2. **Modify trigger keywords:**
```python
self.TRIGGER_KEYWORDS = ['菇菇', '蘑菇', 'custom_word']
```

3. **Change LLM temperature:**
```python
# In planner.py _llm_decide()
"temperature": 0.5  # Higher = more creative, Lower = more consistent
```

4. **Edit system prompt:**
Modify `planner_system_prompt` in `planner.py` to change decision criteria

### Performance

- **Quick decisions:** <1ms (instant)
- **LLM decisions:** ~500-2000ms (depends on API)
- **Fallback decisions:** <10ms (fast rules)

The two-tier system ensures responsiveness while maintaining intelligence!

### Next Steps

With Brain Planner + Context Builder complete, we can now add:

1. **Mood Manager** → Update bot_state.mood dynamically
2. **Expression Learner** → Populate expression_hints
3. **Memory System** → Add memory_snippets
4. **Action System** → More action types (react, wait, etc.)

All will integrate seamlessly with the planner!

---

**Status:** ✅ Brain Planner Complete + Integrated
**Test:** `python test_brain_planner.py`
**Next:** 🎭 Mood Manager or 🗣️ Expression Learner
