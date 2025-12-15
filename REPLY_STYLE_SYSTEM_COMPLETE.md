# 🎨 Reply Style System Complete!

## What Was Built

We've **massively upgraded** how mushBot generates responses! Instead of one generic prompt, the bot now has **6 different reply styles** with custom prompts for each. Plus added **thinking time** and **reply cooldown** to make it feel more human.

---

## 🎭 The 6 Reply Styles

### 1. **Casual** (轻松、随意)
- **When used**: Default style, most common
- **Characteristics**: Short, relaxed, natural
- **Max length**: 20 characters
- **Examples**: "草", "确实", "哈哈哈", "有点东西", "好家伙"

### 2. **Engaged** (热情、投入)
- **When used**: Interested in topic, questions, long messages
- **Characteristics**: Longer responses, thoughtful
- **Max length**: 30 characters
- **Examples**: "这个我知道！", "哦哦我懂了", "说的对啊"

### 3. **Funny** (搞笑、活泼)
- **When used**: Detecting humor, jokes, funny content
- **Characteristics**: Humorous, playful, memes
- **Max length**: 25 characters
- **Examples**: "笑死", "绷不住了", "什么鬼哈哈哈", "经典"

### 4. **Supportive** (友善、鼓励)
- **When used**: Someone needs support, sad keywords
- **Characteristics**: Encouraging but not too serious
- **Max length**: 25 characters
- **Examples**: "加油！", "你可以的", "没事的啦", "还行吧"

### 5. **Sarcastic** (讽刺、调皮)
- **When used**: Bot is annoyed, playful teasing
- **Characteristics**: Witty, teasing, but not mean
- **Max length**: 20 characters
- **Examples**: "是是是", "你说得对", "绷不住了", "6"

### 6. **Minimal** (简短、懒散)
- **When used**: Bot is tired, low energy, images
- **Characteristics**: Very brief, 1-2 characters
- **Max length**: 5 characters
- **Examples**: "草", "6", "？", "啊", "哦"

---

## 🧠 How Style Selection Works

```
Message arrives
    ↓
Check bot mood → Mood preferences
    ↓
Check message features:
    - Has image? → Casual/Funny/Minimal
    - Long text (>100 chars)? → Engaged
    - Funny keywords? → Funny
    - Questions? → Engaged
    - Sad keywords? → Supportive
    ↓
Weighted random selection
    ↓
Generate style-specific prompt
```

### Mood → Style Mapping

| Mood | Preferred Styles |
|------|------------------|
| Excited | Engaged, Funny, Casual |
| Happy | Casual, Engaged, Supportive |
| Tired | **Minimal**, Casual |
| Annoyed | **Sarcastic**, Minimal |
| Shy | Casual, Minimal |
| Neutral | Casual, Engaged |

---

## ⏱️ New Timing Features

### 1. **Thinking Time** (2-5 seconds)
Before showing "typing...", bot waits 2-5 seconds to simulate human reaction time.

```
[MSG] User: 哈哈哈笑死了
[THINKING] 思考 3.4秒...
[typing indicator appears]
[INTERRUPT] 已插话 (funny): 绷不住了
```

Makes the bot feel like it's actually reading and thinking, not instantly responding like a robot.

### 2. **Reply Cooldown** (10 seconds)
Bot can only reply once every 10 seconds to prevent spam.

```
[MSG] User: 第一条消息
[INTERRUPT] 已插话: 哈哈

[MSG] User: 第二条消息 (5 seconds later)
[COOLDOWN] 回复冷却中 (剩余 5.2秒)

[MSG] User: 第三条消息 (12 seconds later)
[INTERRUPT] 已插话: 确实
```

---

## 📝 Style-Specific Prompts

Each style has its own prompt template instead of one big generic prompt:

### Before (Old System):
```
（顺口插一句话，像普通群友随意评价，不超过25字，不问问题）
```

### After (New System):

**Casual:**
```
你是菇菇，一个真实的群友（不是AI助手）。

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
```

**Funny:**
```
你是菇菇，一个真实的群友（不是AI助手）。

当前状态: 你现在很兴奋！
回复风格: 搞笑、活泼

用幽默的方式回应，可以玩个梗或开个玩笑。

要求:
- 不超过25字
- 不要问问题
- 像真人聊天一样自然
- 可以用emoji但别太多
- 别说"作为AI"、"我觉得"这种话

参考例子: 笑死, 绷不住了, 什么鬼哈哈哈, 经典
```

---

## 🔧 Technical Implementation

### Components

**1. ReplyGenerator** (`src/chat/reply/reply_generator.py`)
- Defines 6 style templates
- `select_style()` - Chooses style based on context + mood
- `generate_prompt()` - Creates style-specific prompts
- `should_use_minimal_style()` - Detects fatigue

**2. Updated ai_chat.py**
- Added `reply_generator` instance
- Added `REPLY_COOLDOWN_SECONDS = 10`
- Added `last_reply_times` dict for cooldown tracking
- Updated `_interrupt()` method with:
  - Cooldown check
  - Thinking time delay (2-5s)
  - Style selection
  - Style-specific prompt generation

---

## 📊 Example Scenarios

### Scenario 1: Funny Message
```
User: 哈哈哈笑死我了这个bug
[THINKING] 思考 2.8秒...
[STYLE] 选择回复风格: funny
[INTERRUPT] 已插话 (funny): 绷不住了哈哈哈
```

### Scenario 2: Long Thoughtful Message
```
User: [100字的技术讨论]
[THINKING] 思考 4.2秒...
[STYLE] 选择回复风格: engaged
[INTERRUPT] 已插话 (engaged): 这个我懂，确实是这样的
```

### Scenario 3: Bot is Tired
```
User: 你觉得怎么样？
[Bot energy: 25]
[THINKING] 思考 3.5秒...
[STYLE] 选择回复风格: minimal
[INTERRUPT] 已插话 (minimal): 还行
```

### Scenario 4: Cooldown Active
```
User: 第一条
[INTERRUPT] 已插话: 草

User: 第二条 (3 seconds later)
[COOLDOWN] 回复冷却中 (剩余 7.0秒)
→ Bot stays silent
```

### Scenario 5: Sad User
```
User: 唉，今天又失败了，好难受
[THINKING] 思考 3.1秒...
[STYLE] 选择回复风格: supportive
[INTERRUPT] 已插话 (supportive): 加油啊，下次肯定行的
```

---

## 🎯 Benefits

✅ **More varied responses** - 6 styles vs 1 generic style
✅ **Context-aware** - Style matches mood + message type
✅ **Smaller prompts** - Focused instructions per style
✅ **More human timing** - Thinking delay + reply cooldown
✅ **Less spam** - 10s cooldown prevents bot spam
✅ **Better personality** - Each style has distinct tone

---

## 📈 Quality Improvements

### Before:
```
[INTERRUPT] 已插话: 哈哈是啊
[INTERRUPT] 已插话: 确实啊
[INTERRUPT] 已插话: 对对对
```
(All sound the same, no variation)

### After:
```
[INTERRUPT] 已插话 (funny): 笑死
[INTERRUPT] 已插话 (engaged): 这个我懂！原来是这样
[INTERRUPT] 已插话 (minimal): 草
[INTERRUPT] 已插话 (supportive): 加油啊兄弟
```
(Each reply has distinct personality)

---

## 🧪 Testing

Run the bot and watch the new logs:
```bash
./run.sh

# Look for:
[THINKING] 思考 X.X秒...
[STYLE] 选择回复风格: <style>
[INTERRUPT] 已插话 (<style>): <reply>
[COOLDOWN] 回复冷却中 (剩余 X.X秒)
```

---

## 📁 Files Created/Modified

**Created:**
- `src/chat/reply/__init__.py`
- `src/chat/reply/reply_generator.py`

**Modified:**
- `src/cogs/ai_chat.py` - Added Reply Generator, cooldown, thinking time

---

## 🚀 What's Next?

The reply quality is now much better! Possible next steps:

1. **Expression Learner** - Learn vocabulary from your guild
2. **Long-Term Memory** - Remember past conversations
3. **Relationship Tracker** - Respond differently to different users
4. **Style Preference Learning** - Learn which styles work best
5. **Multi-response Generation** - Generate 3 options and pick best one

---

**Status:** ✅ Reply Style System Complete!  
**Test:** Run `./run.sh` and see varied, natural responses!
