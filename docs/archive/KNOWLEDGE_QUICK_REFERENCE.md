# 知识库命令快速参考

## 🎮 游戏知识

| 命令 | 功能 | 示例 |
|------|------|------|
| `/kb_add_game` | 添加游戏知识 | `/kb_add_game keyword:迪拉熊 topic:迪拉熊（舞萌DX） knowledge:角色描述 game_type:maimai` |
| `/kb_search_game` | 搜索游戏知识 | `/kb_search_game query:迪拉熊 game_type:maimai` |
| `/kb_delete_game` | 删除游戏知识 | `/kb_delete_game keyword:迪拉熊` |
| `/kb_list_games` | 列出所有游戏 | `/kb_list_games` |
| `/kb_export_game` | 导出游戏数据 | `/kb_export_game game_type:maimai` |
| `/kb_clear_game` | 清空游戏数据⚠️ | `/kb_clear_game game_type:maimai confirm:maimai` |

## 💬 网络黑话

| 命令 | 功能 | 示例 |
|------|------|------|
| `/kb_add_slang` | 添加黑话 | `/kb_add_slang keyword:yyds meaning:永远的神` |
| `/kb_search_slang` | 搜索黑话 | `/kb_search_slang query:yyds` |
| `/kb_delete_slang` | 删除黑话 | `/kb_delete_slang keyword:yyds` |

## 📊 统计

| 命令 | 功能 | 示例 |
|------|------|------|
| `/kb_stats` | 查看统计信息 | `/kb_stats` |

## 💡 使用技巧

1. **所有命令响应仅自己可见** - 使用 `ephemeral=True`
2. **关键词应该简洁** - 用于搜索匹配
3. **定期导出备份** - 防止数据丢失
4. **使用统计了解数据** - 定期运行 `/kb_stats`

## ⚠️ 注意事项

- MongoDB必须已配置并启用
- **管理员限制**：只有特定用户 (770774543148384256) 可以使用添加/删除/导出/清空命令
- 所有用户都可以使用搜索和统计命令
- 清空操作不可恢复，请谨慎使用
- 导出的JSON文件可用于备份和迁移
