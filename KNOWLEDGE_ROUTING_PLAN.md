# 知识路由优化方案

## 核心思路
避免每次都把整个知识库喂给 DeepSeek，通过**多阶段路由 + 按需加载**来大幅减少 token 消耗。

---

## 架构流程

```
用户输入: "我鸟白系了"
    ↓
【LLM 1.1】预检测 - 有无看不懂的词？
    ↓ (发现"鸟白系"陌生)
【联网搜索】搜索"鸟白系 是什么意思"
    ↓ (得到: 表示理解/了解)
【LLM 1.2】领域路由 - 这应该放哪个数据库？
    ↓ (判断: slang 领域)
【加载对应知识库】只加载 slang 库 (不加载 game/personal)
    ↓
【LLM 2】去重判断 - 要不要加入知识库？
    ↓ (判断: 不重复，应该添加)
【写入数据库】添加到 internet_slang 集合
```

---

## 数据库结构

### 方案：使用 `category` 字段细分领域

```javascript
// 游戏知识库 - 按 game_type 细分
db.game_knowledge {
  keyword: "maimai",
  game_type: "maimai",  // maimai | arcaea | chunithm | phigros | cytus | other
  topic: "舞萌DX推分技巧",
  knowledge: "...",
  sources: [...],
  learned_at: ISODate(),
  use_count: 0
}

// 网络黑话库
db.internet_slang {
  keyword: "鸟白系",
  meaning: "表示理解或了解 (来自B站弹幕)",
  source: "web_search",
  learned_at: ISODate(),
  use_count: 0
}

// 用户记忆 (已有)
db.user_memories {
  user_id: "123456",
  content: "...",
  memory_type: "long_term",
  ...
}
```

### LLM 可以动态创建 game_type

- LLM 路由时如果识别到新游戏，自动在 `game_type` 字段创建新分类
- 例如：遇到 "osu!" → 自动创建 `game_type: "osu"`
- 不需要预先定义所有游戏类型

---

## 实现细节

### 1. LLM 1.1 - 预检测阶段

**输入**：用户原始查询  
**输出**：JSON 格式

```json
{
  "has_unknown_terms": true,
  "unknown_terms": ["鸟白系"],
  "reasoning": "鸟白系 可能是网络黑话"
}
```

**Prompt 模板**：
```
分析用户查询中是否有你不理解的词汇、梗、黑话。

用户查询: "我鸟白系了"

请以 JSON 格式回复:
{
  "has_unknown_terms": true/false,
  "unknown_terms": ["陌生词1", "陌生词2"],
  "reasoning": "简短说明"
}
```

### 2. 联网搜索 (如果有陌生词)

使用你现有的搜索功能，搜索每个陌生词的含义。

### 3. LLM 1.2 - 领域路由阶段

**输入**：
- 用户查询
- 搜索结果 (如果有)
- 数据库元数据列表 (只有标题、关键词，不含数据)

**输出**：
```json
{
  "domain": "slang",
  "sub_category": null,  // 如果是 game 领域，这里填游戏名
  "confidence": 0.9,
  "reasoning": "这是网络黑话"
}
```

**元数据示例** (轻量级，只传这些给 LLM1.2)：
```
可用知识库:
- game: 游戏知识 [5000条] (子分类: maimai, arcaea, chunithm, ...)
- slang: 网络黑话 [1200条] (示例: yyds, 绝绝子, ...)
- personal: 用户记忆 (动态)
- general: 通用知识
```

### 4. 按需加载知识库

**只加载路由决定的领域**：

```python
# 如果路由到 slang
knowledge = load_slang_knowledge(query)  # 只加载相关的 3-5 条

# 如果路由到 game.maimai
knowledge = load_game_knowledge(game_type="maimai", query)  # 只加载 maimai 相关
```

### 5. LLM 2 - 去重判断

**输入**：
- 新学到的内容
- 该领域现有知识 (已经过滤，只有 5-10 条相关的)

**输出**：
```json
{
  "should_add": true,
  "reason": "不重复，值得添加",
  "deduplicated_content": "鸟白系: 表示理解 (B站弹幕)"
}
```

---

## Token 消耗对比

### 假设知识库规模
- 游戏知识: 5000 tokens
  - maimai: 2000 tokens
  - arcaea: 1500 tokens
  - 其他: 1500 tokens
- 网络黑话: 3000 tokens
- 用户记忆: 2000 tokens
- **总计: 10000 tokens**

### 传统方法
```
每次查询: 10000 tokens (一次性加载全部)
```

### 路由方法
```
LLM 1.1 (预检测): 150 tokens
联网搜索: 0 tokens (外部 API)
LLM 1.2 (路由): 200 tokens (只用元数据)
加载相关知识库: 300 tokens (只加载 slang 中相关的 5 条)
LLM 2 (去重): 200 tokens
-------------------
总计: 850 tokens
节省: 91.5% 🎉
```

---

## 代码实现要点

### 数据库查询优化

```python
# 获取元数据 (不含实际数据)
async def get_domain_metadata():
    metadata = []
    
    # 游戏知识 - 统计各子类型
    game_types = await db.game_knowledge.distinct("game_type")
    game_count = await db.game_knowledge.count_documents({})
    metadata.append({
        "domain": "game",
        "count": game_count,
        "sub_types": game_types,  # ["maimai", "arcaea", ...]
        "sample_keywords": await get_top_keywords("game_knowledge", 10)
    })
    
    # 网络黑话
    slang_count = await db.internet_slang.count_documents({})
    metadata.append({
        "domain": "slang",
        "count": slang_count,
        "sample_keywords": await get_top_keywords("internet_slang", 10)
    })
    
    return metadata
```

### 动态创建游戏子分类

```python
# LLM 路由后，如果识别到新游戏
async def save_game_knowledge(keyword, knowledge, game_type):
    # game_type 由 LLM 决定，可以是任意字符串
    # 例如: "maimai", "osu", "taiko" 等
    await db.game_knowledge.update_one(
        {"keyword": keyword.lower()},
        {
            "$set": {
                "keyword": keyword,
                "game_type": game_type,  # LLM 自动分类
                "knowledge": knowledge,
                "learned_at": datetime.utcnow()
            }
        },
        upsert=True
    )
```

### 精确加载

```python
async def load_relevant_knowledge(domain, query, sub_category=None):
    """只加载最相关的 3-5 条知识."""
    
    if domain == "game" and sub_category:
        # 只加载特定游戏的知识
        keywords = extract_keywords(query)
        cursor = db.game_knowledge.find({
            "game_type": sub_category,
            "keyword": {"$in": keywords}
        }).limit(5)
    
    elif domain == "slang":
        keywords = extract_keywords(query)
        cursor = db.internet_slang.find({
            "keyword": {"$in": keywords}
        }).limit(3)
    
    # ... 其他领域
    
    docs = await cursor.to_list()
    return format_knowledge(docs)
```

---

## 优势总结

✅ **大幅减少 token 消耗** (90%+)  
✅ **响应速度更快** (只查询相关数据)  
✅ **知识库可无限扩展** (不影响单次查询性能)  
✅ **自动学习新领域** (LLM 动态创建分类)  
✅ **避免知识重复** (LLM2 去重)  

---

## 下一步

1. ✅ 已创建 `knowledge_router.py` (基础框架)
2. ✅ 已更新 MongoDB 索引 (支持 `internet_slang`)
3. ⏳ 实现两阶段 LLM 逻辑 (1.1 预检测 + 1.2 路由)
4. ⏳ 添加 `game_type` 字段支持
5. ⏳ 集成到现有的 AI 聊天流程
