"""Knowledge base management commands for Discord bot."""

import logging
import discord
from typing import Optional
from discord.ext import commands

from config import Config
from services.mongodb_manager import get_mongodb_manager
from services.knowledge_router import get_knowledge_router, KnowledgeDomain
from services.ai_engine import AIEngine

logger = logging.getLogger("knowledge_admin")

# 管理员用户ID - 只有这个用户可以使用知识库管理命令
ADMIN_USER_ID = 770774543148384256


class KnowledgeAdminCog(commands.Cog):
    """知识库管理命令集"""
    
    def __init__(self, bot: commands.Bot, cfg: Config) -> None:
        self.bot = bot
        self.cfg = cfg
        self.mongo = get_mongodb_manager()
        self.ai_engine = AIEngine()
        self.knowledge_router = None
        
        if self.mongo.enabled:
            self.knowledge_router = get_knowledge_router(self.mongo, self.ai_engine)
            logger.info("Knowledge Admin Cog initialized with MongoDB")
        else:
            logger.warning("Knowledge Admin Cog initialized without MongoDB - commands will be limited")
    
    def _check_admin(self, user_id: int) -> bool:
        """检查用户是否为supreme管理员 (hardcoded admin)"""
        return user_id == ADMIN_USER_ID
    
    def _check_server_admin(self, ctx: commands.Context) -> bool:
        """检查用户是否为服务器管理员或supreme管理员
        
        Supreme管理员 (hardcoded admin) 可以管理所有服务器
        服务器管理员只能管理自己的服务器
        """
        # Supreme管理员拥有所有权限
        if self._check_admin(ctx.author.id):
            return True
        
        # 检查是否为服务器管理员
        if ctx.guild and ctx.author.guild_permissions.administrator:
            return True
        
        return False
    
    # ===== 游戏知识库命令 =====
    
    @commands.command(name="kb_add_game")
    async def add_game_knowledge(
        self,
        ctx: commands.Context,
        keyword: str,
        topic: str,
        knowledge: str,
        game_type: str
    ):
        """添加游戏知识条目
        
        用法: !kb_add_game <keyword> <topic> <knowledge> <game_type>
        权限: Supreme管理员 或 服务器管理员
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            success = await self.knowledge_router.add_game_knowledge(
                keyword=keyword,
                topic=topic,
                knowledge=knowledge,
                game_type=game_type,
                guild_id=guild_id,
                sources=[f"manual_add_by_{ctx.author.id}"]
            )
            
            if success:
                embed = discord.Embed(
                    title="✅ 游戏知识已添加",
                    color=discord.Color.green()
                )
                embed.add_field(name="关键词", value=keyword, inline=False)
                embed.add_field(name="主题", value=topic, inline=False)
                embed.add_field(name="游戏", value=game_type, inline=True)
                embed.add_field(name="内容", value=knowledge[:100] + "..." if len(knowledge) > 100 else knowledge, inline=False)
                
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ 添加失败，请检查数据库连接")
                
        except Exception as e:
            logger.error(f"Error adding game knowledge: {e}")
            await ctx.send(f"❌ 添加失败: {e}")
    
    @commands.command(name="kb_search_game")
    async def search_game_knowledge(
        self,
        ctx: commands.Context,
        query: str,
        game_type: Optional[str] = None
    ):
        """搜索游戏知识
        
        用法: !kb_search_game <query> [game_type]
        """
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 构建查询条件
            query_filter = {
                "$or": [
                    {"guild_id": str(guild_id) if guild_id else None},
                    {"is_global": True}
                ]
            }
            if game_type:
                query_filter["game_type"] = game_type.lower()
            
            # 关键词匹配
            keywords = query.lower().split()
            if keywords:
                query_filter["keyword"] = {"$in": keywords}
            
            cursor = self.mongo.db.game_knowledge.find(query_filter).limit(10)
            results = await cursor.to_list(length=10)
            
            if not results:
                await ctx.send(f"❌ 没有找到与 '{query}' 相关的游戏知识")
                return
            
            embed = discord.Embed(
                title=f"🎮 游戏知识搜索结果",
                description=f"搜索: `{query}`" + (f" | 游戏: `{game_type}`" if game_type else ""),
                color=discord.Color.blue()
            )
            
            for idx, result in enumerate(results[:5], 1):
                game_tag = result.get('game_type', 'unknown')
                keyword = result.get('keyword', 'N/A')
                topic = result.get('topic', 'N/A')
                knowledge = result.get('knowledge', 'N/A')
                
                field_value = f"**关键词:** {keyword}\n**内容:** {knowledge[:100]}{'...' if len(knowledge) > 100 else ''}"
                embed.add_field(
                    name=f"{idx}. [{game_tag}] {topic}",
                    value=field_value,
                    inline=False
                )
            
            if len(results) > 5:
                embed.set_footer(text=f"还有 {len(results) - 5} 条结果未显示")
            
            await ctx.send(embed=embed)
            
        except Exception as e:
            logger.error(f"Error searching game knowledge: {e}")
            await ctx.send(f"❌ 搜索失败: {e}")
    
    @commands.command(name="kb_delete_game")
    async def delete_game_knowledge(
        self,
        ctx: commands.Context,
        keyword: str
    ):
        """删除游戏知识
        
        用法: !kb_delete_game <keyword>
        权限: Supreme管理员 (所有服务器) 或 服务器管理员 (仅本服务器)
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 先查找条目 (只在当前服务器)
            entry = await self.mongo.db.game_knowledge.find_one({
                "keyword": keyword.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            if not entry:
                await ctx.send(f"❌ 没有找到关键词为 '{keyword}' 的知识条目")
                return
            
            # 删除条目 (只删除当前服务器的)
            result = await self.mongo.db.game_knowledge.delete_one({
                "keyword": keyword.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            if result.deleted_count > 0:
                embed = discord.Embed(
                    title="✅ 游戏知识已删除",
                    color=discord.Color.red()
                )
                embed.add_field(name="关键词", value=keyword, inline=False)
                embed.add_field(name="主题", value=entry.get('topic', 'N/A'), inline=False)
                embed.add_field(name="游戏", value=entry.get('game_type', 'N/A'), inline=True)
                
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ 删除失败")
                
        except Exception as e:
            logger.error(f"Error deleting game knowledge: {e}")
            await ctx.send(f"❌ 删除失败: {e}")
    
    # ===== 网络黑话/梗库命令 =====
    
    @commands.command(name="kb_add_slang")
    async def add_slang(
        self,
        ctx: commands.Context,
        keyword: str,
        *,
        meaning: str
    ):
        """添加网络黑话
        
        用法: !kb_add_slang <keyword> <meaning>
        权限: Supreme管理员 或 服务器管理员
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            success = await self.knowledge_router.add_slang_to_db(
                keyword=keyword,
                meaning=meaning,
                guild_id=guild_id,
                source=f"manual_add_by_{ctx.author.id}"
            )
            
            if success:
                embed = discord.Embed(
                    title="✅ 黑话已添加",
                    color=discord.Color.green()
                )
                embed.add_field(name="关键词", value=keyword, inline=False)
                embed.add_field(name="含义", value=meaning, inline=False)
                
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ 添加失败，请检查数据库连接")
                
        except Exception as e:
            logger.error(f"Error adding slang: {e}")
            await ctx.send(f"❌ 添加失败: {e}")
    
    @commands.command(name="kb_search_slang")
    async def search_slang(
        self,
        ctx: commands.Context,
        *,
        query: str
    ):
        """搜索网络黑话
        
        用法: !kb_search_slang <query>
        """
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 模糊搜索 (当前服务器 + 全局)
            cursor = self.mongo.db.internet_slang.find({
                "keyword": {"$regex": query, "$options": "i"},
                "$or": [
                    {"guild_id": str(guild_id) if guild_id else None},
                    {"is_global": True}
                ]
            }).limit(10)
            
            results = await cursor.to_list(length=10)
            
            if not results:
                await ctx.send(f"❌ 没有找到与 '{query}' 相关的黑话")
                return
            
            embed = discord.Embed(
                title=f"💬 黑话搜索结果",
                description=f"搜索: `{query}`",
                color=discord.Color.purple()
            )
            
            for idx, result in enumerate(results[:10], 1):
                keyword = result.get('keyword', 'N/A')
                meaning = result.get('meaning', 'N/A')
                use_count = result.get('use_count', 0)
                
                embed.add_field(
                    name=f"{idx}. {keyword}",
                    value=f"{meaning}\n*使用次数: {use_count}*",
                    inline=False
                )
            
            await ctx.send(embed=embed)
            
        except Exception as e:
            logger.error(f"Error searching slang: {e}")
            await ctx.send(f"❌ 搜索失败: {e}")
    
    @commands.command(name="kb_delete_slang")
    async def delete_slang(
        self,
        ctx: commands.Context,
        *,
        keyword: str
    ):
        """删除网络黑话
        
        用法: !kb_delete_slang <keyword>
        权限: Supreme管理员 (所有服务器) 或 服务器管理员 (仅本服务器)
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 先查找条目 (只在当前服务器)
            entry = await self.mongo.db.internet_slang.find_one({
                "keyword": keyword.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            if not entry:
                await ctx.send(f"❌ 没有找到关键词为 '{keyword}' 的黑话条目")
                return
            
            # 删除条目 (只删除当前服务器的)
            result = await self.mongo.db.internet_slang.delete_one({
                "keyword": keyword.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            if result.deleted_count > 0:
                embed = discord.Embed(
                    title="✅ 黑话已删除",
                    color=discord.Color.red()
                )
                embed.add_field(name="关键词", value=keyword, inline=False)
                embed.add_field(name="含义", value=entry.get('meaning', 'N/A'), inline=False)
                
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ 删除失败")
                
        except Exception as e:
            logger.error(f"Error deleting slang: {e}")
            await ctx.send(f"❌ 删除失败: {e}")
    
    # ===== 统计和管理命令 =====
    
    @commands.command(name="kb_stats")
    async def knowledge_stats(self, ctx: commands.Context):
        """查看知识库统计
        
        用法: !kb_stats
        """
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 统计各个知识库的条目数量 (当前服务器 + 全局)
            guild_filter = {
                "$or": [
                    {"guild_id": str(guild_id) if guild_id else None},
                    {"is_global": True}
                ]
            }
            game_count = await self.mongo.db.game_knowledge.count_documents(guild_filter)
            slang_count = await self.mongo.db.internet_slang.count_documents(guild_filter)
            memory_count = await self.mongo.db.user_memories.count_documents(guild_filter)
            
            # 获取游戏分类统计
            game_pipeline = [
                {"$match": guild_filter},
                {"$group": {"_id": "$game_type", "count": {"$sum": 1}}},
                {"$sort": {"count": -1}}
            ]
            game_types = await self.mongo.db.game_knowledge.aggregate(game_pipeline).to_list(length=20)
            
            # 获取最常用黑话
            slang_pipeline = [
                {"$match": guild_filter},
                {"$sort": {"use_count": -1}},
                {"$limit": 5}
            ]
            top_slang = await self.mongo.db.internet_slang.aggregate(slang_pipeline).to_list(length=5)
            
            embed = discord.Embed(
                title="📊 知识库统计",
                color=discord.Color.gold()
            )
            
            # 总体统计
            embed.add_field(
                name="📚 总体统计",
                value=f"🎮 游戏知识: **{game_count}** 条\n💬 网络黑话: **{slang_count}** 条\n🧠 用户记忆: **{memory_count}** 条",
                inline=False
            )
            
            # 游戏分类统计
            if game_types:
                game_breakdown = "\n".join([
                    f"• {gt['_id']}: {gt['count']} 条"
                    for gt in game_types[:10]
                ])
                embed.add_field(
                    name="🎮 游戏分类 (Top 10)",
                    value=game_breakdown or "无",
                    inline=False
                )
            
            # 热门黑话
            if top_slang:
                slang_breakdown = "\n".join([
                    f"• {sl.get('keyword', 'N/A')}: {sl.get('use_count', 0)} 次"
                    for sl in top_slang
                ])
                embed.add_field(
                    name="🔥 热门黑话 (Top 5)",
                    value=slang_breakdown or "无",
                    inline=False
                )
            
            await ctx.send(embed=embed)
            
        except Exception as e:
            logger.error(f"Error getting knowledge stats: {e}")
            await ctx.send(f"❌ 获取统计失败: {e}")
    
    @commands.command(name="kb_list_games")
    async def list_game_types(self, ctx: commands.Context):
        """列出所有渨戏类型
        
        用法: !kb_list_games
        """
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 获取当前服务器的渨戏类型
            guild_filter = {
                "$or": [
                    {"guild_id": str(guild_id) if guild_id else None},
                    {"is_global": True}
                ]
            }
            game_types = await self.mongo.db.game_knowledge.distinct("game_type", guild_filter)
            
            # 过滤掉 None 值
            game_types = [gt for gt in game_types if gt is not None]
            
            if not game_types:
                await ctx.send("❌ 数据库中暂无有效的游戏类型（可能存在game_type为空的条目）")
                return
            
            embed = discord.Embed(
                title="🎮 游戏类型列表",
                description=f"共 **{len(game_types)}** 种渨戏",
                color=discord.Color.blue()
            )
            
            # 按字母排序
            game_types_sorted = sorted(game_types)
            
            # 分批显示（每批25个，Discord限制）
            batch_size = 25
            for i in range(0, len(game_types_sorted), batch_size):
                batch = game_types_sorted[i:i+batch_size]
                games_list = "\n".join([f"• {game}" for game in batch])
                
                embed.add_field(
                    name=f"渨戏 ({i+1}-{min(i+batch_size, len(game_types_sorted))})",
                    value=games_list,
                    inline=True
                )
            
            await ctx.send(embed=embed)
            
        except Exception as e:
            logger.error(f"Error listing game types: {e}")
            await ctx.send(f"❌ 获取渨戏列表失败: {e}")
    
    @commands.command(name="kb_export_game")
    async def export_game_knowledge(
        self,
        ctx: commands.Context,
        *,
        game_type: str
    ):
        """导出渨戏知识为JSON
        
        用法: !kb_export_game <game_type>
        权限: Supreme管理员 或 服务器管理员
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            import json
            from datetime import datetime
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 查找所有该渨戏的知识 (当前服务器)
            cursor = self.mongo.db.game_knowledge.find({
                "game_type": game_type.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            results = await cursor.to_list(length=1000)
            
            if not results:
                await ctx.send(f"❌ 没有找到渨戏类型为 '{game_type}' 的知识")
                return
            
            # 清理数据（移除MongoDB内部字段）
            export_data = []
            for doc in results:
                cleaned_doc = {
                    "keyword": doc.get("keyword"),
                    "topic": doc.get("topic"),
                    "knowledge": doc.get("knowledge"),
                    "game_type": doc.get("game_type"),
                    "sources": doc.get("sources", []),
                    "use_count": doc.get("use_count", 0)
                }
                export_data.append(cleaned_doc)
            
            # 生成JSON文件
            json_content = json.dumps(export_data, ensure_ascii=False, indent=2)
            
            # 创建文件
            from io import BytesIO
            filename = f"knowledge_export_{game_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            file_bytes = BytesIO(json_content.encode('utf-8'))
            file = discord.File(fp=file_bytes, filename=filename)
            
            await ctx.send(
                f"✅ 导出成功！共 **{len(results)}** 条知识",
                file=file
            )
            
        except Exception as e:
            logger.error(f"Error exporting game knowledge: {e}")
            await ctx.send(f"❌ 导出失败: {e}")
    
    @commands.command(name="kb_clear_game")
    async def clear_game_knowledge(
        self,
        ctx: commands.Context,
        game_type: str,
        confirm: str
    ):
        """清空指定渨戏的所有知识（危险操作）
        
        用法: !kb_clear_game <game_type> <confirm>
        权限: Supreme管理员 (所有服务器) 或 服务器管理员 (仅本服务器)
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        # 确认检查
        if confirm.lower() != game_type.lower():
            await ctx.send(f"❌ 确认失败！请输入完整的渨戏名称 `{game_type}` 以确认删除")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 统计要删除的条目 (只在当前服务器)
            count = await self.mongo.db.game_knowledge.count_documents({
                "game_type": game_type.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            if count == 0:
                await ctx.send(f"❌ 没有找到渨戏类型为 '{game_type}' 的知识")
                return
            
            # 执行删除 (只删除当前服务器的)
            result = await self.mongo.db.game_knowledge.delete_many({
                "game_type": game_type.lower(),
                "guild_id": str(guild_id) if guild_id else None
            })
            
            embed = discord.Embed(
                title="⚠️ 渨戏知识已清空",
                description=f"渨戏: `{game_type}`\n删除了 **{result.deleted_count}** 条知识",
                color=discord.Color.orange()
            )
            
            await ctx.send(embed=embed)
            logger.warning(f"User {ctx.author.id} cleared all knowledge for game: {game_type}")
            
        except Exception as e:
            logger.error(f"Error clearing game knowledge: {e}")
            await ctx.send(f"❌ 清空失败: {e}")
    
    @commands.command(name="kb_clean_null")
    async def clean_null_game_types(self, ctx: commands.Context):
        """删除game_type为None的条目
        
        用法: !kb_clean_null
        权限: Supreme管理员 (所有服务器) 或 服务器管理员 (仅本服务器)
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            
            # 删除game_type为None的条目 (只在当前服务器)
            result = await self.mongo.db.game_knowledge.delete_many({
                "guild_id": str(guild_id) if guild_id else None,
                "$or": [
                    {"game_type": None},
                    {"game_type": {"$exists": False}}
                ]
            })
            
            if result.deleted_count > 0:
                await ctx.send(f"✅ 已删除 **{result.deleted_count}** 条game_type为空的条目")
                logger.info(f"Cleaned {result.deleted_count} null game_type entries from guild {guild_id}")
            else:
                await ctx.send("✅ 没有找到game_type为空的条目")
        
        except Exception as e:
            logger.error(f"Error cleaning null game types: {e}")
            await ctx.send(f"❌ 清理失败: {e}")
    
    @commands.command(name="kb_make_global")
    async def make_knowledge_global(
        self,
        ctx: commands.Context,
        knowledge_type: str,
        keyword: str
    ):
        """将知识标记为全局 (跨服务器共享)
        
        用法: !kb_make_global <game|slang> <keyword>
        权限: 仅Supreme管理员
        """
        # 权限检查 - 只有supreme管理员可以设置全局知识
        if not self._check_admin(ctx.author.id):
            await ctx.send("❌ 权限不足：只有Supreme管理员可以设置全局知识")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        if knowledge_type not in ["game", "slang"]:
            await ctx.send("❌ 知识类型必须是 game 或 slang")
            return
        
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            collection = self.mongo.db.game_knowledge if knowledge_type == "game" else self.mongo.db.internet_slang
            
            # 查找并更新
            result = await collection.update_one(
                {
                    "keyword": keyword.lower(),
                    "guild_id": str(guild_id) if guild_id else None
                },
                {
                    "$set": {
                        "is_global": True,
                        "guild_id": None
                    }
                }
            )
            
            if result.modified_count > 0:
                await ctx.send(f"✅ 知识 `{keyword}` 已标记为全局 (所有服务器可见)")
                logger.info(f"Made {knowledge_type} knowledge '{keyword}' global")
            else:
                await ctx.send(f"❌ 未找到关键词 `{keyword}` 的{knowledge_type}知识")
        
        except Exception as e:
            logger.error(f"Error making knowledge global: {e}")
            await ctx.send(f"❌ 操作失败: {e}")
    
    @commands.command(name="kb_clear_server")
    async def clear_server_knowledge(
        self,
        ctx: commands.Context,
        confirm: str
    ):
        """清空本服务器的所有知识库数据（危险操作）
        
        用法: !kb_clear_server CONFIRM
        权限: Supreme管理员 (所有服务器) 或 服务器管理员 (仅本服务器)
        
        这将删除：
        - 所有游戏知识
        - 所有网络黑话
        - 所有用户记忆
        
        需要输入 CONFIRM 来确认删除
        """
        # 权限检查
        if not self._check_server_admin(ctx):
            await ctx.send("❌ 权限不足：只有Supreme管理员或服务器管理员可以使用此命令")
            return
        
        if not self.mongo.enabled:
            await ctx.send("❌ MongoDB未启用，无法使用此功能")
            return
        
        guild_id = ctx.guild.id if ctx.guild else None
        
        if not guild_id:
            await ctx.send("❌ 此命令只能在服务器中使用")
            return
        
        # 确认检查 - 需要输入服务器名称的一部分或"CONFIRM"
        server_name = ctx.guild.name if ctx.guild else "Unknown"
        
        # Accept either "CONFIRM" or the server name (case insensitive)
        if confirm.upper() != "CONFIRM" and confirm.lower() not in server_name.lower():
            await ctx.send(
                f"⚠️ **危险操作警告**\n\n"
                f"此命令将删除 **{server_name}** 的**所有知识库数据**，包括：\n"
                f"• 游戏知识\n"
                f"• 网络黑话\n"
                f"• 用户记忆\n\n"
                f"⚠️ **此操作不可恢复！**\n\n"
                f"如果确认删除，请输入以下命令：\n"
                f"`!kb_clear_server CONFIRM`"
            )
            return
        
        try:
            # 统计要删除的数据
            guild_filter = {"guild_id": str(guild_id)}
            
            game_count = await self.mongo.db.game_knowledge.count_documents(guild_filter)
            slang_count = await self.mongo.db.internet_slang.count_documents(guild_filter)
            memory_count = await self.mongo.db.user_memories.count_documents(guild_filter)
            
            total_count = game_count + slang_count + memory_count
            
            if total_count == 0:
                await ctx.send("✅ 本服务器没有任何知识库数据")
                return
            
            # 执行删除
            game_result = await self.mongo.db.game_knowledge.delete_many(guild_filter)
            slang_result = await self.mongo.db.internet_slang.delete_many(guild_filter)
            memory_result = await self.mongo.db.user_memories.delete_many(guild_filter)
            
            embed = discord.Embed(
                title="🗑️ 服务器知识库已清空",
                description=f"服务器ID: `{guild_id}`",
                color=discord.Color.red()
            )
            
            embed.add_field(
                name="删除统计",
                value=(
                    f"🎮 游戏知识: **{game_result.deleted_count}** 条\n"
                    f"💬 网络黑话: **{slang_result.deleted_count}** 条\n"
                    f"🧠 用户记忆: **{memory_result.deleted_count}** 条\n"
                    f"━━━━━━━━━━━━\n"
                    f"📊 总计: **{game_result.deleted_count + slang_result.deleted_count + memory_result.deleted_count}** 条"
                ),
                inline=False
            )
            
            embed.set_footer(text=f"操作者: {ctx.author.display_name} ({ctx.author.id})")
            
            await ctx.send(embed=embed)
            logger.warning(
                f"User {ctx.author.id} cleared all knowledge for server {guild_id}: "
                f"{game_result.deleted_count} game, {slang_result.deleted_count} slang, "
                f"{memory_result.deleted_count} memory"
            )
            
        except Exception as e:
            logger.error(f"Error clearing server knowledge: {e}")
            await ctx.send(f"❌ 清空失败: {e}")
    
    @commands.command(name="kb_server_info")
    async def server_info(self, ctx: commands.Context):
        """显示当前服务器信息和知识库统计
        
        用法: !kb_server_info
        """
        if not ctx.guild:
            await ctx.send("❌ 此命令只能在服务器中使用")
            return
        
        guild = ctx.guild
        guild_id = str(guild.id)
        
        embed = discord.Embed(
            title=f"📊 服务器信息",
            description=f"**服务器名称:** {guild.name}",
            color=discord.Color.blue()
        )
        
        embed.add_field(
            name="🎮 服务器ID",
            value=f"`{guild_id}`",
            inline=False
        )
        
        # 如果MongoDB启用，显示知识库统计
        if self.mongo.enabled:
            try:
                guild_filter = {"guild_id": guild_id}
                
                game_count = await self.mongo.db.game_knowledge.count_documents(guild_filter)
                slang_count = await self.mongo.db.internet_slang.count_documents(guild_filter)
                memory_count = await self.mongo.db.user_memories.count_documents(guild_filter)
                
                embed.add_field(
                    name="📚 知识库统计",
                    value=(
                        f"🎮 游戏知识: **{game_count}** 条\n"
                        f"💬 网络黑话: **{slang_count}** 条\n"
                        f"🧠 用户记忆: **{memory_count}** 条"
                    ),
                    inline=False
                )
            except Exception as e:
                logger.error(f"Error getting server stats: {e}")
                embed.add_field(
                    name="📚 知识库统计",
                    value="无法获取统计数据",
                    inline=False
                )
        
        embed.add_field(
            name="👥 成员信息",
            value=f"总成员数: **{guild.member_count}**",
            inline=False
        )
        
        embed.set_thumbnail(url=guild.icon.url if guild.icon else None)
        embed.set_footer(text="使用 !kb_help 查看所有命令")
        
        await ctx.send(embed=embed)
    
    @commands.command(name="kb_help")
    async def knowledge_help(self, ctx: commands.Context):
        """显示知识库命令帮助
        
        用法: !kb_help
        """
        # 检查用户权限等级
        is_supreme = self._check_admin(ctx.author.id)
        is_server_admin = self._check_server_admin(ctx)
        
        embed = discord.Embed(
            title="📚 知识库命令帮助",
            description="mushBot知识库管理系统",
            color=discord.Color.blue()
        )
        
        # 权限说明
        permission_text = "**你的权限等级:**\n"
        if is_supreme:
            permission_text += "🔱 **Supreme管理员** - 可管理所有服务器的知识库\n"
        elif is_server_admin:
            permission_text += "🛡️ **服务器管理员** - 可管理本服务器的知识库\n"
        else:
            permission_text += "👤 **普通用户** - 可查询知识库\n"
        
        embed.add_field(
            name="👤 权限系统",
            value=permission_text,
            inline=False
        )
        
        # 游戏知识库命令
        game_commands = (
            "**查询命令 (所有用户):**\n"
            "`!kb_search_game <query> [game_type]` - 搜索游戏知识\n"
            "`!kb_list_games` - 列出所有游戏类型\n"
            "\n"
        )
        
        if is_server_admin:
            game_commands += (
                "管理命令 (管理员):**\n"
                "`!kb_add_game <keyword> <topic> <knowledge> <game_type>` - 添加游戏知识\n"
                "`!kb_delete_game <keyword>` - 删除游戏知识 (仅本服务器)\n"
                "`!kb_export_game <game_type>` - 导出游戏知识为JSON\n"
                "`!kb_clear_game <game_type> <confirm>` - 清空指定游戏知识\n"
                "`!kb_clean_null` - 清理无效条目\n"
            )
        
        embed.add_field(
            name="🎮 游戏知识库",
            value=game_commands,
            inline=False
        )
        
        # 网络黑话命令
        slang_commands = (
            "**查询命令 (所有用户):**\n"
            "`!kb_search_slang <query>` - 搜索网络黑话\n"
            "\n"
        )
        
        if is_server_admin:
            slang_commands += (
                "**管理命令 (管理员):**\n"
                "`!kb_add_slang <keyword> <meaning>` - 添加网络黑话\n"
                "`!kb_delete_slang <keyword>` - 删除网络黑话 (仅本服务器)\n"
            )
        
        embed.add_field(
            name="💬 网络黑话库",
            value=slang_commands,
            inline=False
        )
        
        # 统计命令
        stats_commands = (
            "`!kb_stats` - 查看知识库统计\n"
            "`!kb_server_info` - 查看当前服务器信息和知识库统计"
        )
        embed.add_field(
            name="📊 统计命令",
            value=stats_commands,
            inline=False
        )
        
        # 危险命令
        if is_server_admin:
            dangerous_commands = (
                "`!kb_clear_server CONFIRM` - 🗑️ 清空本服务器所有知识库数据 (极度危险)\n"
                "\n"
                "**警告:** 此命令将删除所有游戏知识、黑话、用户记忆，不可恢复！"
            )
            embed.add_field(
                name="⚠️ 危险操作",
                value=dangerous_commands,
                inline=False
            )
        
        # Supreme管理员专属命令
        if is_supreme:
            supreme_commands = (
                "`!kb_make_global <game|slang> <keyword>` - 将知识设为全局共享\n"
                "\n"
                "**注意:** 作为Supreme管理员，你可以删除任何服务器的数据"
            )
            embed.add_field(
                name="🔱 Supreme管理员专属",
                value=supreme_commands,
                inline=False
            )
        
        # 权限约束说明
        if is_server_admin and not is_supreme:
            embed.add_field(
                name="⚠️ 权限约束",
                value=(
                    "• 服务器管理员只能删除本服务器的知识条目\n"
                    "• 无法删除全局共享的知识条目\n"
                    "• 无法设置知识为全局共享\n"
                    "• Supreme管理员拥有所有权限"
                ),
                inline=False
            )
        
        embed.set_footer(text="详细文档请查看: KNOWLEDGE_COMMANDS.md")
        
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot, cfg: Config) -> None:
    """设置函数。"""
    cog = KnowledgeAdminCog(bot, cfg)
    await bot.add_cog(cog)
