# 😊 Reaction System Complete!

## What Was Built

mushBot can now **react with emoji** instead of always replying with text. This makes the bot feel more natural and less intrusive.

### Components Created

#### 1. **Reaction Selector** (`src/chat/reaction/reaction_selector.py`)
Chooses appropriate emoji reactions based on:
- **Message content** - Funny, surprising, agreement keywords
- **Sentiment** - Positive, negative, neutral
- **Features** - Has image, has link, is question
- **Bot mood** - Different emojis for each mood state
- **Context** - Smart selection with reasoning

**Example reactions:**
```python
# Funny content
'哈哈哈笑死了' → 😂, 🤣, 💀

# Surprise
'卧槽牛逼！' → 😲, 😮, 👀

# Agreement  
'确实是这样' → 👍, ✅, 💯

# Images
[user posts image] → 👀, 🔥, ✨

# Questions
'这是什么？' → 🤔, ❓, 🤨
```

#### 2. **Brain Planner Updates** (`src/chat/brain/planner.py`)
Now decides between **3 actions**:
- `reply` - Send text message
- `react` - Add emoji reaction (NEW!)
- `no_reply` - Stay silent

**Decision criteria:**
```
Must reply:
- @mentioned
- Asked a question
- Topic related to bot

Should react:
- Interesting content but don't need to speak
- Want to show acknowledgment
- Simple emotional response
- Don't want to interrupt conversation

No response:
- Irrelevant conversation
- Just replied recently
- In cooldown
```

#### 3. **Integration** (`src/cogs/ai_chat.py`)
- Added `_react_to_message()` method
- Handles REACT decisions from Brain Planner
- Uses `message.add_reaction()` to add Discord emoji
- Lower energy cost (1 vs 3 for text replies)

## How It Works

```
User Message
    ↓
Brain Planner analyzes context
    ↓
Decision: reply / react / no_reply
    ↓
If REACT:
    → ReactionSelector chooses emoji
    → Bot adds emoji reaction to message
    → Costs 1 energy
    → Logs: [REACT] 添加反应: 😂 - 检测到搞笑内容
```

## Example Scenarios

### Scenario 1: Funny Message
```
User: 哈哈哈笑死我了这个bug
[PLANNER] react - 想表达觉得好笑但不打断对话
[REACT] 添加反应: 😂 - 检测到搞笑内容
→ Message gets 😂 reaction
```

### Scenario 2: Image Share
```
User: [posts cool screenshot]
[PLANNER] react - 群友分享了有趣的图片，不需要说话
[REACT] 添加反应: 👀 - 有图片
→ Message gets 👀 reaction
```

### Scenario 3: Direct Question
```
User: 菇菇你觉得呢？
[PLANNER] reply - 话题与我相关，需要回复
[INTERRUPT] 已插话: 我觉得还行啊（
→ Bot sends text message
```

### Scenario 4: Private Conversation
```
User A: 对对对
User B: 就是这样
[PLANNER] no_reply - 两人对话，不插入
→ Bot does nothing
```

## Benefits

✅ **Less intrusive** - Reactions don't interrupt conversations
✅ **More human-like** - People react to messages all the time  
✅ **Energy efficient** - Costs only 1 energy vs 3 for replies
✅ **Shows presence** - Bot acknowledges messages without speaking
✅ **Context-aware** - Brain Planner decides when reactions are appropriate
✅ **Mood-based** - Reactions match bot's emotional state

## Testing

Run the bot and watch for these logs:
```bash
./run.sh

# Look for:
[PLANNER] react - <reasoning>
[REACT] 准备添加反应 in guild <id>
[REACT] 添加反应: <emoji> - <reasoning>
```

Try:
1. Sharing images → Should get 👀 or 🔥
2. Saying funny things → Should get 😂
3. Asking questions → Should get text reply
4. Having 2-person conversations → Should get no response

## Files Modified/Created

**Created:**
- `src/chat/reaction/__init__.py`
- `src/chat/reaction/reaction_selector.py`

**Modified:**
- `src/chat/brain/planner.py` - Added REACT action type and updated system prompt
- `src/cogs/ai_chat.py` - Added `_react_to_message()` and reaction handling
- `src/chat/mood/mood_manager.py` - Added `cost` parameter to `apply_bot_reply_cost()`

## Energy Costs

| Action | Energy Cost |
|--------|-------------|
| Text reply | 3.0 |
| Emoji reaction | 1.0 |
| No response | 0.0 |

## What's Next?

The bot now has a complete MaiBot-style architecture! 🎉

### Recommended Next Features:

1. **🗣️ Expression Learner**
   - Learn speaking patterns from users
   - Mimic guild-specific vocabulary and tone
   - Store learned patterns in MongoDB

2. **🧠 Long-Term Memory**
   - Remember facts about users beyond 5-minute window
   - Recall past conversations: "记得上次你说..."
   - Use vector embeddings for semantic search

3. **👥 Relationship Tracker**
   - Track closeness with each user (stranger → friend)
   - Personalized responses based on relationship
   - Remember user preferences and habits

4. **📊 Statistics Dashboard**
   - Track mood changes over time
   - Interaction patterns and metrics
   - Brain Planner decision success rates

5. **🎨 Custom Emoji Reactions**
   - Add guild-specific custom emojis
   - Learn which reactions work best
   - Adapt to guild culture

---

**Status:** ✅ Reaction System Complete  
**Test:** Run `./run.sh` and watch the bot react naturally!
