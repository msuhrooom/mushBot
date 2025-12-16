# 增强游戏上下文搜索功能

## 概述

当自动学习功能检测到新术语时，系统现在会结合最近使用的游戏数据库来提高搜索准确性。

## 工作原理

### 1. 获取游戏上下文

系统从知识库中获取最近使用的5个游戏类别：

```python
# 示例：最近使用的游戏
["舞萌DX", "hades2", "原神", "明日方舟", "星穹铁道"]
```

### 2. 组合搜索

当需要学习新术语（例如 "adx"）时，系统会：

1. **尝试游戏上下文搜索**：
   - 搜索 "舞萌DX adx"
   - 如果找到 ≥2 个结果，停止搜索
   - 否则继续下一个游戏

2. **后备通用搜索**：
   - 如果所有游戏上下文搜索都没有结果
   - 执行普通搜索 "adx"

### 3. 示例流程

```
用户消息: "有adx就是好啊！在家就可以出勤！"
         ↓
LLM 决定学习: "adx"
         ↓
获取游戏上下文: ["舞萌DX", "hades2", ...]
         ↓
搜索 "舞萌DX adx" → 找到结果 ✓
         ↓
提取知识: "ADX是舞萌DX的外设控制器..."
         ↓
保存到数据库
```

## 主要改进

### MongoDB Manager (`mongodb_manager.py`)

新增方法：
```python
async def get_recent_game_categories(limit: int = 5) -> List[str]
```

- 从 `game_knowledge` 集合获取最近使用的知识条目
- 提取唯一的游戏类别名称
- 排除 "其他" 类别
- 返回最多5个游戏名称

### Knowledge Searcher (`knowledge_searcher.py`)

#### 改进的初始化
```python
def __init__(self, ..., mongo_manager=None)
```
- 接收 MongoDB 管理器以访问游戏上下文

#### 增强的搜索方法
```python
def search_topic(query: str, max_results: int = 5, 
                 game_contexts: Optional[list[str]] = None)
```

- 支持游戏上下文参数
- 优先使用游戏上下文搜索
- 找到足够结果后提前停止
- 失败时回退到通用搜索

#### 异步学习方法
```python
async def learn_topic(topic: str, max_results: int = 5)
```

- 自动获取游戏上下文
- 使用上下文增强搜索

### Auto Learner (`auto_learner.py`)

更新：
- 传递 `mongo_manager` 给 `KnowledgeSearcher`
- 使用 `await` 调用异步的 `learn_topic`

## 使用示例

### 基本使用

```python
from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from services.mongodb_manager import get_mongodb_manager

# 初始化
mongo = get_mongodb_manager()
searcher = KnowledgeSearcher(mongo_manager=mongo)

# 学习新术语（自动使用游戏上下文）
knowledge = await searcher.learn_topic("adx")
```

### 手动指定游戏上下文

```python
# 手动指定游戏上下文
results = searcher.search_topic(
    "adx", 
    game_contexts=["舞萌", "maimai"]
)
```

## 测试

运行测试脚本：

```bash
cd /Users/not_danbin/Desktop/me/Project/mushBot
python test_enhanced_search.py
```

测试脚本会：
1. 初始化 MongoDB 连接
2. 获取最近的游戏上下文
3. 搜索 "adx" 并展示结果
4. 显示学到的知识

## 日志输出示例

```
🔍 Searching with game contexts: ['舞萌DX', 'hades2']
🔍 Trying: 舞萌DX adx
✅ Found 3 results with context '舞萌DX'
📝 Extracting knowledge with LLM...
✅ Knowledge extracted: ADX是舞萌DX的官方外设控制器...
```

## 配置

### 游戏上下文数量

在 `learn_topic` 方法中调整：

```python
game_contexts = await self.mongo.get_recent_game_categories(limit=5)
```

将 `limit=5` 改为其他数字来改变尝试的游戏数量。

### 提前停止条件

在 `search_topic` 方法中调整：

```python
if len(all_results) >= 2:  # 找到2个结果就停止
    break
```

## 优势

1. **更准确的结果**：通过游戏上下文缩小搜索范围
2. **更快的搜索**：找到相关结果后提前停止
3. **智能后备**：没有游戏上下文结果时回退到通用搜索
4. **自适应学习**：基于用户最近使用的游戏自动调整

## 注意事项

- 需要 MongoDB 连接才能获取游戏上下文
- 如果 MongoDB 不可用，会回退到通用搜索
- 游戏上下文基于 `last_used` 时间戳排序
