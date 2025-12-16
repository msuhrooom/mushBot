"""Knowledge Router - Routes queries to appropriate knowledge domains."""

from typing import Dict, List, Optional, Any
from dataclasses import dataclass
import logging
from enum import Enum

logger = logging.getLogger("knowledge_router")


class KnowledgeDomain(Enum):
    """知识库领域分类."""
    GAME = "game"              # 游戏相关 (maimai, 音游等)
    INTERNET_SLANG = "slang"   # 网络黑话/梗
    PERSONAL = "personal"      # 个人记忆
    GENERAL = "general"        # 通用知识
    UNKNOWN = "unknown"        # 未知领域


@dataclass
class DomainMetadata:
    """领域元数据 (仅标题和描述，不包含实际数据)."""
    domain: KnowledgeDomain
    title: str
    description: str
    keywords: List[str]  # 关键词，用于快速匹配
    entry_count: int     # 条目数量


@dataclass
class UnknownTermsDetection:
    """陌生词检测结果 (LLM 1.1)."""
    has_unknown_terms: bool
    unknown_terms: List[str]
    reasoning: str
    context_topic: str = "general"  # 话题领域
    search_hints: Dict[str, str] = None  # 每个陌生词的搜索提示
    
    def __post_init__(self):
        if self.search_hints is None:
            self.search_hints = {}


@dataclass
class RoutingDecision:
    """路由决策结果 (LLM 1.2)."""
    domain: KnowledgeDomain
    sub_category: Optional[str] = None  # 游戏子分类 (maimai/arcaea/...)
    confidence: float = 0.0  # 0-1 之间
    reasoning: str = ""     # 决策理由


class KnowledgeRouter:
    """知识路由器 - 使用轻量级 LLM 决定查询应该路由到哪个知识库."""
    
    def __init__(self, mongodb_manager, ai_engine):
        """初始化路由器.
        
        Args:
            mongodb_manager: MongoDB 管理器
            ai_engine: AI 引擎 (用于调用 LLM)
        """
        self.mongo = mongodb_manager
        self.ai_engine = ai_engine
        
        # 领域元数据缓存 (定期刷新)
        self._domain_metadata: Dict[KnowledgeDomain, DomainMetadata] = {}
        
    async def get_domain_metadata(self) -> List[DomainMetadata]:
        """获取所有知识库的元数据 (标题、描述、关键词).
        
        这个方法只返回轻量级的元数据，不包含实际知识库内容.
        """
        metadata_list = []
        
        # 1. 游戏知识库
        game_count = 0
        game_keywords = []
        if self.mongo and self.mongo.enabled:
            game_count = await self.mongo.db.game_knowledge.count_documents({})
            # 获取所有 keywords 用于快速匹配
            cursor = self.mongo.db.game_knowledge.find({}, {"keyword": 1})
            game_keywords = [doc["keyword"] async for doc in cursor]
        
        metadata_list.append(DomainMetadata(
            domain=KnowledgeDomain.GAME,
            title="游戏知识库",
            description="音游相关知识，包括 maimai、舞萌DX、Arcaea 等",
            keywords=game_keywords[:20],  # 只取前20个作为示例
            entry_count=game_count
        ))
        
        # 2. 网络黑话/梗库
        slang_count = 0
        slang_keywords = []
        if self.mongo and self.mongo.enabled:
            slang_count = await self.mongo.db.internet_slang.count_documents({})
            cursor = self.mongo.db.internet_slang.find({}, {"keyword": 1})
            slang_keywords = [doc["keyword"] async for doc in cursor]
        
        metadata_list.append(DomainMetadata(
            domain=KnowledgeDomain.INTERNET_SLANG,
            title="网络黑话库",
            description="互联网流行梗、黑话、缩写等，例如 'yyds'、'鸟白系'",
            keywords=slang_keywords[:20],
            entry_count=slang_count
        ))
        
        # 3. 个人记忆库
        metadata_list.append(DomainMetadata(
            domain=KnowledgeDomain.PERSONAL,
            title="用户记忆",
            description="与特定用户的对话历史和个人偏好",
            keywords=["用户", "记忆", "个人", "喜好"],
            entry_count=0  # 动态的，不统计
        ))
        
        # 4. 通用知识
        metadata_list.append(DomainMetadata(
            domain=KnowledgeDomain.GENERAL,
            title="通用知识",
            description="常识性问题，不需要特定知识库",
            keywords=[],
            entry_count=0
        ))
        
        return metadata_list
    
    async def detect_unknown_terms(
        self, 
        user_query: str,
        conversation_context: Optional[str] = None
    ) -> UnknownTermsDetection:
        """阶段 1.1: 检测用户查询中的陌生词汇.
        
        Args:
            user_query: 用户查询
            conversation_context: 对话上下文 (最近几条消息)
            
        Returns:
            UnknownTermsDetection 检测结果
        """
        context_part = ""
        if conversation_context:
            context_part = f"\n\n对话上下文:\n{conversation_context}\n"
        
        detection_prompt = f"""分析用户查询中是否有你不理解的词汇、网络梗、黑话、游戏术语。
{context_part}
用户查询: "{user_query}"

重要：
1. 考虑上下文话题，推断陌生词可能属于哪个领域
2. 如果是游戏相关，尝试识别具体游戏名
3. 生成的 search_hint 应该包含上下文关键信息
4. 菇菇是你的名字，不需要查询

请以 JSON 格式回复:
{{
  "has_unknown_terms": true/false,
  "unknown_terms": ["陌生词1", "陌生词2"],
  "reasoning": "简短说明",
  "context_topic": "话题领域 (game/slang/general)",
  "search_hints": {{
    "陌生词1": "带上下文的搜索词 (e.g. 'hades2 真结局')",
    "陌生词2": "..."
  }}
}}"""

        try:
            response = await self.ai_engine.simple_chat(
                detection_prompt,
                temperature=0.3,
                max_tokens=150
            )
            
            import json
            data = json.loads(response)
            
            detection = UnknownTermsDetection(
                has_unknown_terms=data["has_unknown_terms"],
                unknown_terms=data.get("unknown_terms", []),
                reasoning=data.get("reasoning", ""),
                context_topic=data.get("context_topic", "general"),
                search_hints=data.get("search_hints", {})
            )
            
            logger.info(
                f"Unknown terms detection: {detection.has_unknown_terms}, "
                f"terms: {detection.unknown_terms}, topic: {detection.context_topic}"
            )
            
            return detection
            
        except Exception as e:
            logger.error(f"Error detecting unknown terms: {e}")
            return UnknownTermsDetection(
                has_unknown_terms=False,
                unknown_terms=[],
                reasoning="检测失败"
            )
    
    async def route_query(
        self, 
        user_query: str, 
        user_id: int,
        search_results: Optional[Dict[str, str]] = None
    ) -> RoutingDecision:
        """阶段 1.2: 路由查询到合适的知识领域.
        
        Args:
            user_query: 用户查询
            user_id: 用户 ID
            search_results: 联网搜索结果 (如果有陌生词)
            
        Returns:
            RoutingDecision 路由决策
        """
        # 获取领域元数据
        metadata_list = await self.get_domain_metadata()
        
        # 构建路由 prompt
        metadata_text = "\n".join([
            f"- {m.domain.value}: {m.title} ({m.description}) "
            f"[条目数: {m.entry_count}, 示例关键词: {', '.join(m.keywords[:5])}]"
            for m in metadata_list
        ])
        
        # 添加搜索结果 (如果有)
        search_context = ""
        if search_results:
            search_context = "\n\n搜索结果:\n"
            for term, result in search_results.items():
                search_context += f"- {term}: {result}\n"
        
        routing_prompt = f"""你是一个知识路由器。根据用户查询和搜索结果，判断应该从哪个知识库获取信息。

可用知识库:
{metadata_text}
{search_context}
用户查询: "{user_query}"

请分析:
1. 这个查询属于哪个领域？(game/slang/personal/general)
2. 如果是游戏领域，是哪个具体游戏？(maimai/arcaea/chunithm/osu/...)
   - 如果是新游戏，请给出游戏名作为 sub_category

请以 JSON 格式回复:
{{
  "domain": "game/slang/personal/general",
  "sub_category": "游戏名(仅game领域需要)/null",
  "confidence": 0.0-1.0,
  "reasoning": "简短理由"
}}"""

        # 调用轻量级 LLM (第一阶段)
        try:
            response = await self.ai_engine.simple_chat(
                routing_prompt,
                temperature=0.3,  # 低温度，确保稳定输出
                max_tokens=200
            )
            
            # 解析 JSON 响应
            import json
            decision_data = json.loads(response)
            
            decision = RoutingDecision(
                domain=KnowledgeDomain(decision_data["domain"]),
                sub_category=decision_data.get("sub_category"),
                confidence=decision_data["confidence"],
                reasoning=decision_data["reasoning"]
            )
            
            logger.info(
                f"Route decision for '{user_query}': {decision.domain.value} "
                f"(sub: {decision.sub_category}, confidence: {decision.confidence:.2f})"
            )
            
            return decision
            
        except Exception as e:
            logger.error(f"Error routing query: {e}")
            # 降级: 返回通用领域
            return RoutingDecision(
                domain=KnowledgeDomain.GENERAL,
                confidence=0.5,
                reasoning="路由失败，使用通用处理"
            )
    
    async def load_domain_knowledge(
        self, 
        domain: KnowledgeDomain, 
        user_id: Optional[int] = None,
        query: Optional[str] = None,
        sub_category: Optional[str] = None
    ) -> str:
        """按需加载指定领域的知识库内容.
        
        只在路由决策后调用，只加载相关领域的数据.
        
        Args:
            domain: 知识领域
            user_id: 用户 ID (用于个人记忆)
            query: 查询文本 (用于检索最相关的条目)
            sub_category: 子分类 (游戏名称)
            
        Returns:
            格式化的知识库内容文本
        """
        if domain == KnowledgeDomain.GAME:
            return await self._load_game_knowledge(query, sub_category)
        
        elif domain == KnowledgeDomain.INTERNET_SLANG:
            return await self._load_slang_knowledge(query)
        
        elif domain == KnowledgeDomain.PERSONAL:
            return await self._load_personal_memory(user_id)
        
        elif domain == KnowledgeDomain.GENERAL:
            return ""  # 不需要特殊知识库
        
        else:
            return ""
    
    async def _load_game_knowledge(
        self, 
        query: Optional[str],
        game_type: Optional[str] = None
    ) -> str:
        """加载游戏知识库.
        
        Args:
            query: 查询文本
            game_type: 游戏类型 (如 maimai, arcaea, 等)
        """
        if not self.mongo or not self.mongo.enabled:
            return ""
        
        try:
            # 构建查询条件
            query_filter = {}
            
            # 如果指定了游戏类型，只查询该类型
            if game_type:
                query_filter["game_type"] = game_type.lower()
            
            # 关键词匹配
            keywords = query.lower().split() if query else []
            if keywords:
                query_filter["keyword"] = {"$in": keywords}
            
            cursor = self.mongo.db.game_knowledge.find(query_filter).limit(5)
            docs = await cursor.to_list(length=5)
            
            if not docs:
                game_label = f" ({game_type})" if game_type else ""
                return f"游戏知识库{game_label}为空"
            
            knowledge_text = f"【游戏知识库{' - ' + game_type if game_type else ''}】\n"
            for doc in docs:
                game_tag = f"[{doc.get('game_type', 'unknown')}] "
                knowledge_text += f"- {game_tag}{doc['topic']}: {doc['knowledge']}\n"
            
            return knowledge_text
            
        except Exception as e:
            logger.error(f"Error loading game knowledge: {e}")
            return ""
    
    async def _load_slang_knowledge(self, query: Optional[str]) -> str:
        """加载网络黑话库."""
        if not self.mongo or not self.mongo.enabled:
            return ""
        
        try:
            keywords = query.lower().split() if query else []
            
            if keywords:
                cursor = self.mongo.db.internet_slang.find(
                    {"keyword": {"$in": keywords}}
                ).limit(5)
            else:
                cursor = self.mongo.db.internet_slang.find().limit(5)
            
            docs = await cursor.to_list(length=5)
            
            if not docs:
                return "黑话库为空"
            
            knowledge_text = "【网络黑话库】\n"
            for doc in docs:
                knowledge_text += f"- {doc['keyword']}: {doc['meaning']}\n"
            
            return knowledge_text
            
        except Exception as e:
            logger.error(f"Error loading slang knowledge: {e}")
            return ""
    
    async def _load_personal_memory(self, user_id: Optional[int]) -> str:
        """加载个人记忆."""
        if not user_id or not self.mongo or not self.mongo.enabled:
            return ""
        
        try:
            memories = await self.mongo.get_memories(
                user_id=user_id,
                memory_type="long_term",
                limit=5
            )
            
            if not memories:
                return "暂无个人记忆"
            
            memory_text = "【用户记忆】\n"
            for mem in memories:
                memory_text += f"- {mem['content']}\n"
            
            return memory_text
            
        except Exception as e:
            logger.error(f"Error loading personal memory: {e}")
            return ""
    
    async def should_add_to_knowledge(
        self, 
        domain: KnowledgeDomain,
        new_content: str,
        existing_knowledge: str
    ) -> Dict[str, Any]:
        """判断是否应该将新内容添加到知识库 (第二阶段 LLM).
        
        Args:
            domain: 知识领域
            new_content: 新学到的内容
            existing_knowledge: 现有知识库内容
            
        Returns:
            决策结果 {"should_add": bool, "reason": str, "deduplicated": str}
        """
        decision_prompt = f"""你是知识库管理员。判断是否应该将新内容添加到知识库。

领域: {domain.value}

现有知识库:
{existing_knowledge}

新内容:
{new_content}

请分析:
1. 新内容是否与现有知识重复？
2. 新内容是否有价值？
3. 如果添加，应该如何去重/合并？

以 JSON 格式回复:
{{
  "should_add": true/false,
  "reason": "理由",
  "deduplicated_content": "去重后的内容或null"
}}"""

        try:
            response = await self.ai_engine.simple_chat(
                decision_prompt,
                temperature=0.3,
                max_tokens=300
            )
            
            import json
            decision = json.loads(response)
            
            logger.info(
                f"Knowledge add decision for {domain.value}: "
                f"{decision['should_add']} - {decision['reason']}"
            )
            
            return decision
            
        except Exception as e:
            logger.error(f"Error deciding knowledge addition: {e}")
            return {
                "should_add": False,
                "reason": f"决策失败: {e}",
                "deduplicated_content": None
            }
    
    async def add_slang_to_db(
        self, 
        keyword: str, 
        meaning: str, 
        guild_id: Optional[int] = None,
        source: str = "web_search",
        is_global: bool = False
    ) -> bool:
        """将新黑话添加到数据库.
        
        Args:
            keyword: 黑话关键词
            meaning: 含义解释
            guild_id: Discord 服务器 ID (按服务器存储)
            source: 来源
            is_global: 是否为全局知识 (跨服务器共享)
            
        Returns:
            是否成功
        """
        if not self.mongo or not self.mongo.enabled:
            return False
        
        try:
            from datetime import datetime
            
            # 查询条件: keyword + guild_id
            query = {"keyword": keyword.lower()}
            if not is_global and guild_id is not None:
                query["guild_id"] = str(guild_id)
            
            result = await self.mongo.db.internet_slang.update_one(
                query,
                {
                    "$set": {
                        "meaning": meaning,
                        "source": source,
                        "guild_id": str(guild_id) if guild_id else None,
                        "is_global": is_global,
                        "learned_at": datetime.utcnow(),
                        "use_count": 0
                    }
                },
                upsert=True
            )
            
            logger.info(f"Slang added to DB - Keyword: {keyword}, Guild: {guild_id}, Global: {is_global}, Modified: {result.modified_count}")
            return True
            
        except Exception as e:
            logger.error(f"Error adding slang to DB: {e}")
            return False
    
    async def add_game_knowledge(
        self,
        keyword: str,
        topic: str,
        knowledge: str,
        game_type: str,
        guild_id: Optional[int] = None,
        sources: List[str] = None,
        is_global: bool = False
    ) -> bool:
        """将游戏知识添加到数据库.
        
        Args:
            keyword: 关键词
            topic: 主题
            knowledge: 知识内容
            game_type: 游戏类型 (LLM 动态决定)
            guild_id: Discord 服务器 ID (按服务器存储)
            sources: 来源列表
            is_global: 是否为全局知识 (跨服务器共享)
            
        Returns:
            是否成功
        """
        if not self.mongo or not self.mongo.enabled:
            return False
        
        try:
            from datetime import datetime
            
            # 查询条件: keyword + guild_id
            query = {"keyword": keyword.lower()}
            if not is_global and guild_id is not None:
                query["guild_id"] = str(guild_id)
            
            result = await self.mongo.db.game_knowledge.update_one(
                query,
                {
                    "$set": {
                        "keyword": keyword,
                        "topic": topic,
                        "knowledge": knowledge,
                        "game_type": game_type.lower(),  # LLM 自动分类
                        "guild_id": str(guild_id) if guild_id else None,
                        "is_global": is_global,
                        "sources": sources or [],
                        "learned_at": datetime.utcnow(),
                        "use_count": 0
                    }
                },
                upsert=True
            )
            
            logger.info(
                f"Game knowledge added - Keyword: {keyword}, "
                f"Game: {game_type}, Guild: {guild_id}, Global: {is_global}, Modified: {result.modified_count}"
            )
            return True
            
        except Exception as e:
            logger.error(f"Error adding game knowledge: {e}")
            return False


# Global instance
_knowledge_router: Optional[KnowledgeRouter] = None


def get_knowledge_router(mongodb_manager, ai_engine) -> KnowledgeRouter:
    """获取全局知识路由器实例."""
    global _knowledge_router
    if _knowledge_router is None:
        _knowledge_router = KnowledgeRouter(mongodb_manager, ai_engine)
        logger.info("Knowledge Router initialized")
    return _knowledge_router
