# 知识库管理命令文档

这套Discord命令允许你通过Discord界面直接管理mushBot的知识数据库。所有命令都使用Discord的Slash Command（斜杠命令）系统。

## 前置要求

- MongoDB必须配置并启用
- Bot需要有发送消息和使用应用命令的权限
- **只有特定管理员用户可以使用写操作命令**（添加、删除、导出、清空）
- 任何用户都可以使用查询命令（搜索、统计、列表）

## 命令列表

### 🎮 游戏知识库命令

#### `/kb_add_game` - 添加游戏知识
添加一条新的游戏知识到数据库。

**参数：**
- `keyword` (必填): 关键词，用于搜索匹配（如：迪拉熊、maimai、hades）
- `topic` (必填): 主题标题（如：迪拉熊（舞萌DX））
- `knowledge` (必填): 知识内容描述
- `game_type` (必填): 游戏类型（如：maimai, arcaea, hades2）

**示例：**
```
/kb_add_game 
  keyword: 迪拉熊
  topic: 迪拉熊（舞萌DX）
  knowledge: 舞萌DX中的角色，是一只可爱的熊猫造型
  game_type: maimai
```

#### `/kb_search_game` - 搜索游戏知识
搜索游戏知识库中的条目。

**参数：**
- `query` (必填): 搜索关键词
- `game_type` (可选): 筛选特定游戏类型

**示例：**
```
/kb_search_game query: 迪拉熊
/kb_search_game query: boss game_type: hades2
```

#### `/kb_delete_game` - 删除游戏知识
删除指定关键词的游戏知识条目。

**参数：**
- `keyword` (必填): 要删除的知识关键词

**示例：**
```
/kb_delete_game keyword: 迪拉熊
```

#### `/kb_list_games` - 列出所有游戏类型
显示数据库中所有已存在的游戏类型。

**示例：**
```
/kb_list_games
```

#### `/kb_export_game` - 导出游戏知识
将指定游戏的所有知识导出为JSON文件。

**参数：**
- `game_type` (必填): 要导出的游戏类型

**示例：**
```
/kb_export_game game_type: maimai
```

#### `/kb_clear_game` - 清空游戏知识（危险）
⚠️ **危险操作** - 删除指定游戏的所有知识条目。

**参数：**
- `game_type` (必填): 要清空的游戏类型
- `confirm` (必填): 输入游戏名称以确认删除

**示例：**
```
/kb_clear_game game_type: maimai confirm: maimai
```

---

### 💬 网络黑话/梗库命令

#### `/kb_add_slang` - 添加网络黑话
添加一条新的网络黑话/梗到数据库。

**参数：**
- `keyword` (必填): 黑话关键词（如：yyds、鸟白系）
- `meaning` (必填): 含义解释

**示例：**
```
/kb_add_slang 
  keyword: yyds
  meaning: 永远的神，用于形容某人或某事非常厉害
```

#### `/kb_search_slang` - 搜索网络黑话
搜索网络黑话库（支持模糊匹配）。

**参数：**
- `query` (必填): 搜索关键词

**示例：**
```
/kb_search_slang query: yyds
```

#### `/kb_delete_slang` - 删除网络黑话
删除指定的黑话条目。

**参数：**
- `keyword` (必填): 要删除的黑话关键词

**示例：**
```
/kb_delete_slang keyword: yyds
```

---

### 📊 统计和管理命令

#### `/kb_stats` - 查看知识库统计
显示知识库的整体统计信息，包括：
- 各类知识库的条目数量
- 游戏分类统计（Top 10）
- 热门黑话（Top 5，按使用次数）

**示例：**
```
/kb_stats
```

---

## 使用场景示例

### 场景1: 添加新游戏知识
用户在聊天中提到了一个游戏术语，你想把它添加到知识库：

1. 使用 `/kb_add_game` 添加知识
2. 使用 `/kb_search_game` 验证添加成功

### 场景2: 管理某个游戏的知识
你想要查看和管理特定游戏的知识：

1. 使用 `/kb_list_games` 查看所有游戏类型
2. 使用 `/kb_search_game` 搜索该游戏的知识
3. 使用 `/kb_export_game` 导出备份
4. 如果需要，使用 `/kb_delete_game` 删除单个条目

### 场景3: 添加流行梗
发现了新的网络流行语：

1. 使用 `/kb_add_slang` 添加黑话
2. 使用 `/kb_search_slang` 确认添加成功

### 场景4: 定期维护
定期查看知识库状态：

1. 使用 `/kb_stats` 查看整体统计
2. 根据统计信息决定是否需要清理或补充

---

## 权限和安全

- **管理员限制**：只有指定的管理员用户ID (770774543148384256) 可以使用以下命令：
  - 所有添加命令 (`kb_add_game`, `kb_add_slang`)
  - 所有删除命令 (`kb_delete_game`, `kb_delete_slang`)
  - 导出命令 (`kb_export_game`)
  - 清空命令 (`kb_clear_game`)
- **公开命令**：任何用户都可以使用：
  - 搜索命令 (`kb_search_game`, `kb_search_slang`)
  - 统计命令 (`kb_stats`, `kb_list_games`)
- 所有命令默认使用 `ephemeral=True`，即响应消息只对命令发起者可见
- 删除和清空操作需要确认，防止误操作
- 清空操作会在日志中记录操作者ID

## 技术细节

### 数据结构

**游戏知识 (game_knowledge):**
```json
{
  "keyword": "string",        // 关键词（唯一索引）
  "topic": "string",          // 主题
  "knowledge": "string",      // 知识内容
  "game_type": "string",      // 游戏类型
  "sources": ["string"],      // 来源
  "learned_at": "datetime",   // 学习时间
  "use_count": "number"       // 使用次数
}
```

**网络黑话 (internet_slang):**
```json
{
  "keyword": "string",        // 关键词（唯一索引）
  "meaning": "string",        // 含义
  "source": "string",         // 来源
  "learned_at": "datetime",   // 学习时间
  "use_count": "number"       // 使用次数
}
```

### MongoDB集合

- `game_knowledge`: 游戏知识库
- `internet_slang`: 网络黑话库
- `user_memories`: 用户记忆（统计中显示但不可编辑）

---

## 故障排除

### 命令不显示
1. 确认bot已经启动并连接到Discord
2. 确认bot有使用应用命令的权限
3. 等待几分钟让Discord同步命令

### "MongoDB未启用"错误
1. 检查环境变量 `MONGODB_URI` 是否设置
2. 确认MongoDB服务正在运行
3. 检查bot日志中的MongoDB连接信息

### 搜索无结果
1. 确认关键词完全匹配（游戏知识使用精确匹配）
2. 尝试使用不同的关键词
3. 使用 `/kb_stats` 查看是否有数据

---

## 未来改进建议

- [ ] 添加批量导入功能（从JSON/CSV文件）
- [ ] 添加知识编辑功能（而不是删除后重新添加）
- [ ] 添加知识审核功能（需要管理员批准）
- [ ] 添加更多搜索选项（标签、日期范围等）
- [ ] 添加知识评分/反馈系统
- [ ] 支持图片/链接附件
