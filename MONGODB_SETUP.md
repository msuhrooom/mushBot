# MongoDB 配置说明

mushBot 现在支持使用 MongoDB 进行数据存储，提供更强大和可靠的持久化能力。

## 功能特性

### 自动过期清理（TTL）
- **会话数据**：7天后自动删除
- **消息历史**：24小时后自动删除
- **反馈数据**：30天后自动删除

### 数据集合（Collections）

1. **sessions** - AI 对话会话
   - 存储用户/频道的对话历史
   - 保留最近10条消息用于上下文

2. **message_history** - 消息历史记录
   - 记录频道内的所有消息
   - 用于分析和学习

3. **feedback** - 用户反馈
   - 记录用户对 bot 回复的反应
   - 用于自我学习改进

4. **guild_stats** - 频道统计
   - 聊天风格分析
   - 插话成功率统计

5. **user_preferences** - 用户偏好
   - 个人交互习惯
   - 话题偏好分析

## 安装配置

### 1. 安装依赖

```bash
pip install -r src/requirements.txt
```

这将安装：
- `motor>=3.3.2` - 异步 MongoDB 驱动
- `pymongo>=4.6.0` - MongoDB Python 客户端

### 2. 设置 MongoDB

#### 选项 A：使用 MongoDB Atlas（云服务，推荐）

1. 访问 [MongoDB Atlas](https://www.mongodb.com/cloud/atlas)
2. 创建免费账号
3. 创建一个免费的 M0 集群
4. 创建数据库用户（记住用户名和密码）
5. 设置网络访问：添加你的 IP 或允许所有 IP（0.0.0.0/0）
6. 获取连接字符串，格式类似：
   ```
   mongodb+srv://<username>:<password>@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority
   ```

#### 选项 B：本地 MongoDB

1. 安装 MongoDB Community Edition
   - macOS: `brew install mongodb-community`
   - Ubuntu: `sudo apt-get install mongodb`
   - Windows: 从官网下载安装包

2. 启动 MongoDB 服务
   ```bash
   # macOS
   brew services start mongodb-community
   
   # Ubuntu
   sudo systemctl start mongodb
   
   # Windows
   net start MongoDB
   ```

3. 本地连接字符串：
   ```
   mongodb://localhost:27017
   ```

### 3. 配置环境变量

编辑 `.env` 文件，添加 MongoDB 连接字符串：

```bash
# Discord Bot Token
DISCORD_TOKEN=your_discord_token_here

# DeepSeek API Key
DEEPSEEK_API_KEY=your_deepseek_api_key_here

# MongoDB 连接字符串（新增）
MONGODB_URI=mongodb+srv://username:password@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority
```

**注意**：
- 替换 `<username>` 和 `<password>` 为你的实际凭证
- 如果不配置 `MONGODB_URI`，bot 会自动使用 JSON 文件存储（向后兼容）

### 4. 运行 Bot

```bash
./run.sh
```

首次运行时，bot 会自动：
1. 连接到 MongoDB
2. 创建必要的索引
3. 设置 TTL 自动清理

## 功能说明

### 降级保护

如果 MongoDB 连接失败或不可用，bot 会自动回退到 JSON 文件存储，确保功能正常运行。

日志会显示：
```
MongoDB not configured, using JSON file storage
```

### 数据迁移

现有的 JSON 会话数据会在首次使用时自动保留为后备。新数据会优先存储到 MongoDB。

### 性能优化

- **缓存机制**：减少数据库查询
- **异步操作**：不阻塞 Discord bot 主循环
- **批量写入**：提高写入效率

## 监控和维护

### 查看数据

使用 MongoDB Compass 或 Atlas 界面查看数据：

1. 连接到你的数据库
2. 选择 `mushbot` 数据库
3. 浏览各个集合

### 手动清理

虽然有 TTL 自动清理，你也可以手动清理：

```javascript
// 清理所有过期会话
db.sessions.deleteMany({ expires_at: { $lt: new Date() } })

// 清理所有过期消息
db.message_history.deleteMany({ expires_at: { $lt: new Date() } })
```

### 备份

建议定期备份重要数据：

```bash
# 导出所有数据
mongodump --uri="your_mongodb_uri" --out=backup/

# 恢复数据
mongorestore --uri="your_mongodb_uri" backup/
```

## 故障排查

### 连接失败

检查：
1. MongoDB URI 格式是否正确
2. 用户名密码是否正确
3. 网络访问设置（Atlas）
4. MongoDB 服务是否运行（本地）

### 日志查看

Bot 会输出详细的 MongoDB 操作日志：

```
[INFO] MongoDB connection initialized successfully
[INFO] MongoDB indexes created successfully
```

如果看到错误：
```
[ERROR] Failed to connect to MongoDB: ...
[WARNING] MongoDB not configured, using JSON file storage
```

说明 MongoDB 连接有问题，但 bot 仍会正常运行（使用 JSON）。

## 下一步

MongoDB 存储就绪后，可以开始集成自我学习功能，包括：
- 反馈收集
- 风格分析
- 动态参数调整

详见开发计划文档。
