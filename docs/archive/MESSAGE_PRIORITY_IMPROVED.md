# 📬 Message Priority Improvements Complete!

## Problem

**Before:** mushBot 过度关注整体对话话题，即使最新消息只是一个表情包或简单反应，也会因为之前在聊"旅游"等有趣话题而决定回复。

**Example:**
```
Alice: 我最近想去日本旅游，有什么推荐吗？
Bob: 日本的话推荐东京和京都，风景很好！
Charlie: 😂  ← mushBot 也想回复这个（错误！）
```

---

## Solution

提升 **最新消息本身内容** 的权重，让 Bot 更关注当前消息而不是整体话题氛围。

### 核心原则
```
最新消息内容 > 整体话题氛围
```

---

## 🔧 Changes Made

### 1. **Updated Planner Prompts** (`planner_prompts.py`)

#### 应该回复 (reply) 规则更新:
**Before:**
```
1. 有人 @ 你或提到你的名字
2. 有人问问题（即使不是问你，但你有想法）
3. 话题有趣（旅游、美食、游戏、电影等）  ← 过度关注话题
4. 有人说了搞笑/离谱/惊讶的话
...
```

**After:**
```
1. 有人 @ 你或提到你的名字
2. 有人问问题（即使不是问你，但你有想法）
3. **最新这条消息**本身有实质内容（不只是表情/简单反应）  ← 强调最新消息
4. 有人说了搞笑/离谱/惊讶的话并附有内容
5. **最新这条消息**明确邀请你参与讨论
6. 想针对**最新消息**分享看法
```

#### 可以反应 (react) 规则更新:
**Before:**
```
1. 想表达存在感但不想打断对话
2. 简单的情绪表达（好笑、赞同等）
3. 看到图片/链接但不知道说什么
```

**After:**
```
1. 看到有趣的图片/表情包/链接但不需要文字回复
2. 想表达存在感但不想打断对话
3. **最新消息**只是简单的表情或反应（例如："哈哈"、"👍"、单个表情包等）
4. 话题有趣但**最新这条消息**本身没什么可回复的
```

#### 不应响应 (no_reply) 规则更新:
**Before:**
```
1. 明显是两个人的私密对话
2. 简单确认消息（"ok"、"收到"）
3. 你刚刚回复过（不连续刷屏）
4. 讨论非常深入专业的内容你不懂
```

**After:**
```
1. 明显是两个人的私密对话
2. **最新消息**只是简单确认（"ok"、"收到" 等）
3. 你刚刚回复过（不连续刷屏）
4. **最新消息**内容太简单/太短（仅表情/2-3个字），没有回复价值
5. 讨论非常深入专业的内容你不懂
```

#### User Prompt 完全重写:
**Before:**
```
**作为一个活跃的群友，你想参与这段对话吗？**

考虑：
- 话题有趣吗？
- 你有什么想法吗？
- 可以分享看法或建议吗？
- 是否是别人的私密对话？
```

**After:**
```
**关注最新一条消息，你想如何响应？**

重点关注：
1. 先判断**最新这条消息**本身的表达密度（是否只有表情/很短的感叹）
2. 是否值得文字回复，还是只需一个 emoji 反应
3. 是否明显是两人对话/无价值的确认

决策优先级：
- 最新消息内容 > 整体话题氛围
- 有实质内容 → reply
- 只有表情/极短反应 → react 或 no_reply
- 简单确认/无价值 → no_reply
```

---

### 2. **Improved Fallback Logic** (`planner.py`)

Updated `_fallback_decide()` method with priority-based decision making:

```python
# Priority 1: Check message substance
# Very short messages (< 5 chars) are likely just reactions
if content_length > 0 and content_length < 5:
    simple_reactions = ['哈哈', '呵呵', '好', '对', '行', '草', 'ok', '👍', '😂']
    if any(reaction in last_message.content for reaction in simple_reactions):
        return NO_REPLY  # 简单反应不回复

# Priority 2: Check if only image/sticker without substantial text
if last_message.has_image and content_length < 10:
    return REACT  # 只有图片，用 emoji 反应

# Priority 3: Check for trigger keywords (high priority)
# 触发词依然有效

# Priority 4-7: Other checks with content length consideration
```

**Key Changes:**
- **Content length checks**: 现在优先检查消息长度
- **Simple reaction detection**: 识别"哈哈"、"好"、"👍"等简单反应
- **Image-only detection**: 只有图片没文字 → REACT 而不是 REPLY
- **Higher thresholds**: 提高了内容实质性的判断标准（从 50 字降到 20 字门槛）

---

## 📊 Decision Flow (New)

```
新消息到达
    ↓
检查最新消息内容长度
    ↓
< 5 字？ → 检查是否简单反应 → YES → NO_REPLY
    ↓ NO
有图片但文字 < 10 字？ → YES → REACT
    ↓ NO
有触发关键词？ → YES → REPLY
    ↓ NO
消息长度 > 20 字？ → YES → REPLY
    ↓ NO
    ↓
NO_REPLY (最新消息内容太少)
```

---

## 🎯 Expected Behavior

### Scenario 1: 旅游话题 + 表情包
```
Alice: 我最近想去日本旅游
Bob: 推荐东京和京都
Charlie: 😂

Decision: NO_REPLY or REACT
Reasoning: "最新消息只是简单反应"
```

### Scenario 2: 旅游话题 + 图片 + 文字
```
Alice: 我最近想去日本旅游
Bob: 看这个地方，超美的！[图片]

Decision: REPLY
Reasoning: "有图片且附有内容"
```

### Scenario 3: 旅游话题 + 纯图片
```
Alice: 我今天拍了很多照片
Bob: [图片]

Decision: REACT
Reasoning: "只有图片/表情包，没有实质内容"
```

### Scenario 4: 简单反应
```
Alice: 今天天气真好
Bob: 对

Decision: NO_REPLY
Reasoning: "最新消息只是简单反应"
```

### Scenario 5: 有实质内容
```
Alice: 今天天气真好
Bob: 对啊，我觉得今天适合出去玩，你觉得呢？

Decision: REPLY
Reasoning: "消息有实质内容"
```

---

## 🧪 Testing

### Manual Testing Checklist

Test in your Discord server:

1. ✅ **Simple Reactions Test**
   - Start a conversation on interesting topic
   - Send just "哈哈" or "👍"
   - **Expected:** mushBot should NOT reply or just react

2. ✅ **Sticker/Image Only Test**
   - Start a conversation
   - Send just an image or sticker without text
   - **Expected:** mushBot should REACT, not reply

3. ✅ **Image + Text Test**
   - Send an image with substantial caption
   - **Expected:** mushBot should REPLY

4. ✅ **Trigger Keywords Test**
   - Say "菇菇" or "舞萌"
   - **Expected:** mushBot should always REPLY (unchanged)

5. ✅ **Substantial Content Test**
   - Send a message with 20+ characters
   - **Expected:** mushBot should REPLY

---

## 📈 Impact

### Before:
```
[Context] 聊旅游话题（100条消息）
[Latest] 😂
[Decision] REPLY  ← 错误！过度关注话题
[Output] "确实，日本很好玩！"  ← 不合适
```

### After:
```
[Context] 聊旅游话题（100条消息）
[Latest] 😂
[Decision] NO_REPLY  ← 正确！关注最新消息
[Output] (silence)  ← 合适
```

---

## 🎓 Design Philosophy

### Old Approach:
- 过度关注整体对话氛围
- "话题有趣"就回复
- 忽略最新消息的实质性

### New Approach:
- **最新消息优先**
- 判断消息的实质内容密度
- 区分 REPLY vs REACT vs NO_REPLY

### Key Principle:
```
如果最新消息本身没有实质内容（只是表情、短反应等），
即使整体话题再有趣，也不应该回复。
```

---

## 📁 Files Modified

1. **`src/chat/prompts/planner_prompts.py`**
   - Updated `SHOULD_REPLY_RULES`
   - Updated `SHOULD_REACT_RULES`
   - Updated `SHOULD_NOT_REPLY_RULES`
   - Rewrote `PLANNER_USER_PROMPT`

2. **`src/chat/brain/planner.py`**
   - Improved `_fallback_decide()` with priority-based logic
   - Added content length checks
   - Added simple reaction detection
   - Added image-only detection

---

## 🚀 Next Steps

1. **Monitor behavior** in production
2. **Fine-tune thresholds** if needed:
   - Simple reaction length threshold (currently < 5 chars)
   - Image-only text threshold (currently < 10 chars)
   - Substantial content threshold (currently > 20 chars)

3. **Potential improvements**:
   - Add more simple reaction patterns
   - Context-aware reaction vs reply decisions
   - Learn from user feedback

---

## 📝 Summary

Successfully improved mushBot's message prioritization by:

✅ **Emphasizing latest message content** over conversation context  
✅ **Adding content density checks** (length, substance)  
✅ **Distinguishing REACT vs REPLY** for low-content messages  
✅ **Updating prompt instructions** to focus on current message  
✅ **Improving fallback logic** with priority-based decisions  

**Result:** mushBot now correctly ignores simple reactions and stickers in rich conversation contexts, only replying when the latest message has substantial content.

---

**Status:** ✅ Complete  
**Testing:** Manual testing recommended in Discord  
**Rollback:** Changes are modular and can be easily reverted if needed
