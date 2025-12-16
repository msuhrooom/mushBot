# Phase 2 Enhancement: Auto-Learning System ✅

## Overview

在 Phase 2 基础上新增了**自动联网学习游戏术语**功能，实现智能的知识获取和应用。

## Workflow Example

用户发送："没事，光只是看着迪拉熊也很享受了"

### 智能学习流程（LLM 驱动）

1. **LLM 提取术语** 
   - 调用 DeepSeek API 分析消息
   - Prompt："找出需要解释的专有名词、游戏术语"
   - LLM 输出："迪拉熊"
   - 过滤常见词（没事、光是、看着等）

2. **检查数据库**
   - 查询 MongoDB：未找到 "迪拉熊" 的知识
   - 决定学习该术语

3. **联网搜索学习**
   - 搜索查询："迪拉熊"
   - DuckDuckGo 获取相关网页
   - LLM 提取关键信息并总结
   - 知识简介："迪拉熊是舞萌 DX 的角色形象..."

4. **LLM 分类决策**
   - Prompt："迪拉熊 / 舞萌游戏中的角色 / 看着迪拉熊很享受"
   - 分析现有主题：舞萌DX、原神、方舟、星穹铁道...
   - LLM 决策：“舞萌DX|迪拉熊（舞萌DX）”
   - 分类：舞萌DX，主题：迪拉熊（舞萌DX）

5. **保存知识**
   - 保存到 MongoDB `game_knowledge` 集合
   - topic: "迪拉熊（舞萌DX）"
   - keyword: "dilaxiong" 或 "迪拉熊"
   - category: "舞萌DX"

6. **智能回复**
   - Bot 检测到消息包含 "迪拉熊"
   - 检索知识库找到相关知识
   - 注入到回复 prompt："补充知识：「迪拉熊（舞萌DX）」是舞萌 DX 的角色形象..."
   - AI 生成自然融入知识的回复

## Console Log 输出

```
[MSG #general] User: 白系终于鸟加了

[AUTO-LEARN] Detected 舞萌 context in message: 白系终于鸟加了
[AUTO-LEARN] Extracted potential terms: ['白系']
[AUTO-LEARN] Learning new term: 白系 (context: 舞萌)
🔍 Searching for: 白系 舞萌
✅ Found 3 results
📝 Extracting knowledge with LLM...
✅ Knowledge extracted: 白系是舞萌DX的一首难度曲目，以其复杂的尾杀...
[AUTO-LEARN] ✅ Learned: 白系 - 白系是舞萌DX的一首难度曲目，以其复杂的尾杀...

[PLANNER] reply - Detected game discussion (confidence: 75%)
[INTERRUPT] 准备插话 in guild 123, channel 456
[THINKING] 思考 3.2秒...
[STYLE] 选择回复风格: comment
[KNOWLEDGE] Found knowledge for: 白系
[INTERRUPT] 已插话 (comment): 白系最后尾杀确实难，跪了
```

## Architecture

### New Component: `AutoKnowledgeLearner`

**File:** `src/services/auto_learner.py`

**Key Features:**
- 游戏上下文检测（舞萌、原神、方舟等）
- 游戏特定关键词库
- 中文术语提取（2-4字）
- 过滤常见词和已知术语
- 防重复学习机制

**Game Keywords Database:**
```python
{
    "舞萌": ["鸟加", "鸟", "尾杀", "谱面", "dx", "rating", ...],
    "原神": ["圣遗物", "副本", "深渊", "命座", ...],
    "方舟": ["干员", "技能", "精英化", "天赋", ...],
    "星穹铁道": ["遗器", "光锥", "星魂", ...],
}
```

### Integration Points

1. **AI Chat Cog** (`src/cogs/ai_chat.py`)
   - `_record_message()`: 触发自动学习
   - `_get_relevant_knowledge()`: 回复前检索知识
   - `_interrupt()`: 注入知识到 prompt

2. **Knowledge Search** (`src/chat/knowledge/knowledge_searcher.py`)
   - 已有的 DuckDuckGo 搜索功能
   - LLM 知识提取和总结

3. **MongoDB** (`src/services/mongodb_manager.py`)
   - 已有的 `game_knowledge` 集合
   - `save_knowledge()` / `get_knowledge()` 方法

## Configuration

### Game Keywords

可以在 `src/services/auto_learner.py` 中添加更多游戏和关键词：

```python
self.game_keywords = {
    "舞萌": ["鸟加", "尾杀", ...],
    "你的游戏": ["特有术语1", "特有术语2", ...],
}
```

### Term Pattern

默认提取 2-4 个中文字符的词汇：
```python
self.term_pattern = re.compile(r'[\u4e00-\u9fff]{2,4}')
```

### Common Words Filter

过滤常见词避免误学习：
```python
common_words = {
    "终于", "已经", "现在", "今天", ...
}
```

## API

### AutoKnowledgeLearner

```python
from services.auto_learner import get_auto_learner

auto_learner = get_auto_learner(mongo)

# Analyze and learn
learned_term = await auto_learner.analyze_and_learn(
    message_content="白系终于鸟加了",
    user_id=123456,
    guild_id=789
)

# Clear cache (testing)
auto_learner.clear_learned_cache()
```

## Testing

### 1. 发送包含游戏术语的消息

```
用户: 白系终于鸟加了
```

观察 console log：
- 检测到游戏上下文
- 提取未知术语
- 搜索并学习
- 保存知识

### 2. 再次提到相同术语

```
用户: 白系太难了
```

观察：
- Bot 检索到已学习的知识
- 回复中自然融入知识
- 不会重复学习（已在缓存）

### 3. 查看学到的知识

```
!knowledge 白系
```

输出：
```
「白系（舞萌）」

白系是舞萌DX的一首难度曲目，以其复杂的尾杀而闻名...

使用次数：2
```

### 4. 检查 MongoDB

```javascript
db.game_knowledge.find({"keyword": "白系"})
```

输出：
```json
{
  "keyword": "白系",
  "topic": "白系（舞萌）",
  "knowledge": "白系是舞萌DX的一首难度曲目...",
  "sources": ["https://...", "https://..."],
  "learned_at": ISODate("2025-12-15T..."),
  "use_count": 2
}
```

## Features

✅ **自动检测游戏上下文** - 基于关键词识别游戏  
✅ **智能术语提取** - 过滤常见词，提取游戏术语  
✅ **联网搜索学习** - DuckDuckGo + LLM 提取知识  
✅ **防重复学习** - 缓存 + 数据库检查  
✅ **知识注入回复** - Bot 回复时自然使用学到的知识  
✅ **异步非阻塞** - 不影响消息处理速度  
✅ **Console 日志** - 清晰的学习过程日志  

## Limitations & Future Improvements

### Current Limitations

1. **单次学习一个术语** - 每条消息只学习第一个未知术语
2. **简单的上下文检测** - 基于关键词匹配
3. **固定的游戏列表** - 需要手动添加游戏关键词
4. **中文限定** - 主要针对中文游戏术语

### Future Improvements

**Phase 2.5?**

1. **批量学习** - 一次学习多个术语
2. **智能上下文检测** - 使用 LLM 判断游戏类型
3. **知识关联** - 建立术语之间的关系网络
4. **多语言支持** - 英文、日文游戏术语
5. **学习优先级** - 根据术语重要性排序
6. **知识过期机制** - 自动更新过时知识
7. **用户反馈** - 允许用户纠正错误知识

## Comparison with Manual Learning

### 手动学习 (`!learn` 命令)
- ✅ 用户明确指定学习内容
- ✅ 立即获得学习结果
- ❌ 需要用户主动触发
- ❌ 打断对话流程

### 自动学习（新功能）
- ✅ 完全自动，无需用户操作
- ✅ 静默学习，不打断对话
- ✅ 基于实际对话需求
- ⚠️ 可能学习不相关内容（误判）
- ⚠️ 依赖游戏关键词库

## Integration with Phase 2

自动学习是 Phase 2 的**增强功能**，与现有系统协同工作：

- **Memory System**: 记录重要的游戏讨论到长期记忆
- **User Profiler**: 识别用户的游戏兴趣
- **Learning Task**: 可以扩展到定期更新知识库
- **Knowledge Database**: 共用 `game_knowledge` 集合

## Credits

- **DuckDuckGo Search**: 网页搜索
- **DeepSeek API**: LLM 知识提取
- **Phase 1 Infrastructure**: 异步任务系统
- **Phase 2 Foundation**: 学习系统架构
