# ✅ MongoDB 配置完成

## 配置信息

- **MongoDB 类型**: 本地 MongoDB
- **连接地址**: `mongodb://localhost:27017`
- **数据库名称**: `mushbot`
- **状态**: ✅ 已测试并正常工作

## 已创建的集合

1. ✅ **sessions** - AI 对话会话（7天自动过期）
2. ✅ **message_history** - 消息历史（24小时自动过期）
3. ✅ **feedback** - 用户反馈（30天自动过期）
4. ✅ **guild_stats** - 频道统计
5. ✅ **user_preferences** - 用户偏好

## 测试结果

所有功能测试通过：
- ✅ 连接成功
- ✅ 索引创建成功（包括 TTL 自动过期）
- ✅ 会话读写
- ✅ 消息记录
- ✅ 反馈收集
- ✅ 统计数据
- ✅ 用户偏好

## 常用命令

### 查看数据库状态
```bash
mongosh mushbot --eval "db.stats()"
```

### 查看集合中的文档数量
```bash
mongosh mushbot --eval "db.sessions.countDocuments()"
mongosh mushbot --eval "db.message_history.countDocuments()"
```

### 查看最近的会话
```bash
mongosh mushbot --eval "db.sessions.find().limit(5).pretty()"
```

### 查看最近的消息
```bash
mongosh mushbot --eval "db.message_history.find().sort({timestamp:-1}).limit(10).pretty()"
```

### 查看反馈统计
```bash
mongosh mushbot --eval "db.feedback.aggregate([{$group:{_id:'$user_reaction',count:{$sum:1}}}])"
```

### 手动清理所有数据（慎用）
```bash
mongosh mushbot --eval "db.sessions.deleteMany({})"
mongosh mushbot --eval "db.message_history.deleteMany({})"
mongosh mushbot --eval "db.feedback.deleteMany({})"
```

## MongoDB 服务管理

### 检查服务状态
```bash
brew services list | grep mongodb
```

### 停止 MongoDB 服务
```bash
brew services stop mongodb-community
```

### 启动 MongoDB 服务
```bash
brew services start mongodb-community
```

### 重启 MongoDB 服务
```bash
brew services restart mongodb-community
```

## 使用图形界面管理

推荐使用 **MongoDB Compass** 来可视化管理数据：

1. 下载安装：https://www.mongodb.com/try/download/compass
2. 连接字符串：`mongodb://localhost:27017`
3. 选择 `mushbot` 数据库

## 注意事项

1. **数据自动过期**：
   - 会话数据保留7天
   - 消息历史保留24小时
   - 反馈数据保留30天

2. **备份建议**：
   如果需要保留重要数据，定期备份：
   ```bash
   mongodump --db=mushbot --out=backup/$(date +%Y%m%d)/
   ```

3. **恢复数据**：
   ```bash
   mongorestore --db=mushbot backup/20231214/mushbot/
   ```

## 下一步

现在 MongoDB 已配置完成，bot 会自动：
- 将所有会话数据存储到 MongoDB
- 记录消息历史用于分析
- 收集用户反馈
- 统计频道和用户数据

运行 bot：
```bash
./run.sh
```

Bot 启动时会显示：
```
[INFO] MongoDB connection initialized successfully
[INFO] MongoDB indexes created successfully
```

## 故障排查

如果遇到连接问题：

1. 确认 MongoDB 服务正在运行：
   ```bash
   brew services list | grep mongodb
   ```

2. 查看 MongoDB 日志：
   ```bash
   tail -f ~/Library/Logs/Homebrew/mongodb-community/mongod.log
   ```

3. 测试连接：
   ```bash
   mongosh --eval "db.version()"
   ```

4. 重新运行测试：
   ```bash
   python test_mongodb.py
   ```
