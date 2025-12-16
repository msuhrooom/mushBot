"""Auto Knowledge Learner - Detects unknown game terms and learns them automatically."""

import re
import os
import asyncio
import logging
import httpx
from typing import Optional, Set, List
from chat.knowledge.knowledge_searcher import KnowledgeSearcher
from chat.knowledge.topics import detect_topic

logger = logging.getLogger("auto_learner")


class AutoKnowledgeLearner:
    """Automatically detects and learns unknown game terminology.
    
    Workflow:
    1. User says: "白系终于鸟加了"
    2. Detect game context (舞萌 keywords: 鸟加)
    3. Extract unknown terms (白系)
    4. Search and learn: "白系 舞萌"
    5. Save to knowledge database
    6. Bot can then reply with learned knowledge
    """
    
    def __init__(self, mongo_manager=None, knowledge_router=None):
        """初始化 auto learner.
        
        Args:
            mongo_manager: MongoDB manager for knowledge storage
            knowledge_router: Knowledge router for saving knowledge with guild_id
        """
        self.mongo = mongo_manager
        self.knowledge_router = knowledge_router
        self.api_key = os.getenv("DEEPSEEK_API_KEY")
        self.base_url = "https://api.deepseek.com/v1/chat/completions"
        
        # Track what we've already learned to avoid re-learning
        self._learned_terms: Set[str] = set()
        
        # Game-specific keywords that indicate game context
        self.game_keywords = {
            "舞萌": ["鸟加", "鸟", "尾杀", "谱面", "dx", "rating", "定数", "ap", "fc", "连", "押", "滑", "迪拉熊", "曲目", "难度"],
            "原神": ["圣遗物", "副本", "深渊", "命座", "精炼", "突破"],
            "方舟": ["干员", "技能", "精英化", "天赋", "模组"],
            "星穹铁道": ["遗器", "光锥", "星魂", "命途"],
        }
        
        # Enable relaxed mode: learn interesting terms even without game context
        self.relaxed_mode = True
        
        # Patterns to extract potential unknown terms
        # Match Chinese characters (2-4 chars) that might be game terms
        self.term_pattern = re.compile(r'[\u4e00-\u9fff]{2,4}')
    
    async def analyze_and_learn(self, message_content: str, user_id: int, guild_id: int) -> Optional[str]:
        """Analyze message and learn unknown game terms using LLM.
        
        LLM-driven workflow:
        1. LLM extracts all uncertain terms from message
        2. Fetch current knowledge base
        3. LLM decides what to learn and how to categorize
        4. Execute LLM's decision
        
        Args:
            message_content: User message content
            user_id: User ID
            guild_id: Guild ID
            
        Returns:
            Learned term if any, None otherwise
        """
        try:
            # Step 1: Get current knowledge base summary
            knowledge_base = await self._get_knowledge_base_summary()
            
            # Step 2: Let LLM analyze and decide
            decision = await self._llm_analyze_and_decide(message_content, knowledge_base)
            
            if not decision or not decision.get('should_learn'):
                logger.debug(f"[AUTO-LEARN] LLM decided not to learn from: {message_content[:30]}")
                return None
            
            # Step 3: Execute LLM's decision
            term = decision['term']
            is_slang = decision.get('is_slang', False)
            logger.info(f"[AUTO-LEARN] LLM decided to learn: {term} (is_slang: {is_slang})")
            
            # Search for knowledge (with guild_id)
            knowledge_searcher = KnowledgeSearcher(mongo_manager=self.mongo, guild_id=guild_id)
            knowledge = await knowledge_searcher.learn_topic(term, max_results=3)
            
            if not knowledge:
                logger.warning(f"[AUTO-LEARN] Failed to learn: {term}")
                return None
            
            # Validate knowledge quality - if it's clearly irrelevant, skip it
            if self._is_knowledge_irrelevant(term, knowledge.summary):
                logger.warning(f"[AUTO-LEARN] Knowledge seems irrelevant, skipping: {term}")
                return None
            
            # Step 4: Save according to LLM's classification (with guild_id)
            if self.knowledge_router:
                # Route to appropriate knowledge base based on is_slang flag
                if is_slang or decision.get('category', '').lower() == '网络黑话':
                    # Save as internet slang
                    success = await self.knowledge_router.add_slang_to_db(
                        keyword=term.lower(),
                        meaning=knowledge.summary,
                        guild_id=guild_id,
                        source=f"auto_learn_{guild_id}"
                    )
                    
                    if success:
                        self._learned_terms.add(term)
                        logger.info(
                            f"[AUTO-LEARN] ✅ Learned slang: {term} "
                            f"(guild: {guild_id}) - {knowledge.summary[:50]}..."
                        )
                        return term
                else:
                    # Save as game knowledge
                    game_type = decision.get('category', 'other').lower()
                    
                    success = await self.knowledge_router.add_game_knowledge(
                        keyword=term.lower(),
                        topic=decision['topic'],
                        knowledge=knowledge.summary,
                        game_type=game_type,
                        guild_id=guild_id,
                        sources=knowledge.sources[:3]
                    )
                    
                    if success:
                        self._learned_terms.add(term)
                        logger.info(
                            f"[AUTO-LEARN] ✅ Learned: {term} → {game_type} "
                            f"(guild: {guild_id}, {decision['reason']}) - {knowledge.summary[:50]}..."
                        )
                        return term
                
                logger.warning(f"[AUTO-LEARN] Failed to save knowledge for: {term}")
            
            return None
            
        except Exception as e:
            logger.error(f"[AUTO-LEARN] Error in analyze_and_learn: {e}")
            return None
    
    async def _get_knowledge_base_summary(self) -> str:
        """Get summary of existing knowledge base.
        
        Returns:
            String summary of known topics and keywords
        """
        if not self.mongo or not self.mongo.enabled:
            return "暂无知识库"
        
        try:
            # Get all knowledge entries (limit to recent 50)
            # This is a simplified version - in production you might want to cache this
            from services.mongodb_manager import get_mongodb_manager
            mongo = get_mongodb_manager()
            
            # Get sample of knowledge base
            cursor = mongo.db.game_knowledge.find().limit(50)
            entries = await cursor.to_list(length=50)
            
            if not entries:
                return "暂无知识库"
            
            # Group by topic/category
            topics = {}
            for entry in entries:
                topic = entry.get('topic', '')
                keyword = entry.get('keyword', '')
                # Extract category from topic (e.g., "迪拉熊（舞萌DX）" -> "舞萌DX")
                if '（' in topic and '）' in topic:
                    category = topic.split('（')[1].split('）')[0]
                else:
                    category = '其他'
                
                if category not in topics:
                    topics[category] = []
                topics[category].append(keyword)
            
            # Format summary
            summary_parts = []
            for category, keywords in topics.items():
                keywords_str = ', '.join(keywords[:5])  # Show first 5
                count = len(keywords)
                if count > 5:
                    keywords_str += f"... (共{count}个)"
                summary_parts.append(f"- {category}: {keywords_str}")
            
            return "\n".join(summary_parts)
            
        except Exception as e:
            logger.error(f"[AUTO-LEARN] Error getting knowledge base summary: {e}")
            return "知识库获取失败"
    
    async def _llm_analyze_and_decide(self, message: str, knowledge_base: str) -> Optional[dict]:
        """Let LLM analyze message and decide what to learn.
        
        Args:
            message: User message
            knowledge_base: Summary of existing knowledge
            
        Returns:
            Decision dict with: should_learn, term, category, topic, reason
        """
        if not self.api_key:
            logger.warning("[AUTO-LEARN] No API key, cannot use LLM decision")
            return None
        
        try:
            prompt = f"""你是一个知识管理助手。分析用户消息，决定是否需要学习新知识。

用户消息："{message}"

已有知识库：
{knowledge_base}

任务：
1. 提取消息中所有可能需要解释的专有名词、游戏术语、角色名等
2. 检查这些术语是否已在知识库中
3. 决定是否需要学习，如果需要，应该归类到哪个主题

输出格式（JSON）：
```json
{{
  "should_learn": true/false,
  "term": "需要学习的术语",
  "category": "分类名（舞萌DX/原神/方舟/星穹铁道/动漫/音乐/网络黑话/其他）",
  "topic": "完整主题名（如：迪拉熊（舞萌DX））",
  "reason": "决策理由",
  "is_slang": true/false
}}
```

注意：
- 网络流行语、梗、俗语应该分类为"网络黑话"，并设置is_slang=true
- 游戏专有名词（角色、装备、技能、地名等）分类为对应游戏，is_slang=false

决策原则：
- 如果消息是日常闲聊、抱怨、情绪表达（如"爆了"、"累了"、"疯了"），should_learn=false
- 如果术语已在知识库，should_learn=false
- 如果是新的游戏术语、角色名、技能名、装备名，should_learn=true
- 如果是网络梗/流行语/俗语，分类为"网络黑话"而不是游戏知识
- 优先学习最重要的一个术语
- 根据上下文判断分类，如果不确定就选"其他"
- 只学习有具体含义的专有名词，不学习语气词、动词、形容词

示例1 - 应该学习的游戏术语：
输入："没事，光只是看着迪拉熊也很享受了"
知识库：- 舞萌DX: 白系, 鸟加
输出：
```json
{{
  "should_learn": true,
  "term": "迪拉熊",
  "category": "舞萌DX",
  "topic": "迪拉熊（舞萌DX）",
  "reason": "迪拉熊不在知识库，可能是舞萌相关术语",
  "is_slang": false
}}
```

示例2 - 不应学习的情绪表达：
输入："我要和你爆了"
知识库：- 舞萌DX: 白系, 鸟加
输出：
```json
{{
  "should_learn": false,
  "term": "",
  "category": "",
  "topic": "",
  "reason": "这是日常情绪表达/口语，'爆了'在这里是动词，不是专有名词，不需学习",
  "is_slang": false
}}
```

现在分析上面的消息："""
            
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 200,
                "temperature": 0.3
            }
            
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(self.base_url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            output = result["choices"][0]["message"]["content"].strip()
            
            # Extract JSON from markdown code block if present
            if "```json" in output:
                output = output.split("```json")[1].split("```")[0].strip()
            elif "```" in output:
                output = output.split("```")[1].split("```")[0].strip()
            
            # Parse JSON
            import json
            decision = json.loads(output)
            
            logger.info(
                f"[AUTO-LEARN] LLM decision: {decision.get('should_learn')} - "
                f"{decision.get('term', 'N/A')} - {decision.get('reason', '')}"
            )
            
            return decision
            
        except Exception as e:
            logger.error(f"[AUTO-LEARN] LLM decision failed: {e}")
            return None
    
    async def _llm_extract_terms(self, message: str) -> List[str]:
        """Use LLM to extract unknown/uncertain terms from message.
        
        Args:
            message: Message content
            
        Returns:
            List of potentially unknown terms
        """
        if not self.api_key:
            logger.debug("[AUTO-LEARN] No API key, fallback to regex extraction")
            return self._fallback_extract_terms(message)
        
        try:
            prompt = f"""分析这句话，找出其中可能需要解释的专有名词、游戏术语、角色名等：

"{message}"

要求：
1. 只输出名词，用逗号分隔
2. 不要输出常见词（如：今天、没事、很、了等）
3. 如果没有需要解释的词，输出"无"
4. 专注于可能是游戏、动漫、专业领域的术语

示例：
输入："白系终于鸟加了"
输出：白系

输入："没事，光只是看着迪拉熊也很享受了"
输出：迪拉熊

输入："今天天气真好"
输出：无

现在分析上面的句子："""
            
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 50,
                "temperature": 0.3
            }
            
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(self.base_url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            output = result["choices"][0]["message"]["content"].strip()
            
            # Parse output
            if output == "无" or not output:
                logger.debug(f"[AUTO-LEARN] LLM found no terms in: {message[:30]}")
                return []
            
            # Split by comma and clean
            terms = [t.strip() for t in output.split(",") if t.strip()]
            logger.info(f"[AUTO-LEARN] LLM extracted terms from '{message[:30]}': {terms}")
            return terms
            
        except Exception as e:
            logger.error(f"[AUTO-LEARN] LLM extraction failed: {e}")
            return self._fallback_extract_terms(message)
    
    async def _llm_classify_knowledge(self, term: str, knowledge_summary: str, context: str) -> Optional[dict]:
        """Use LLM to classify knowledge and decide category.
        
        Args:
            term: The term learned
            knowledge_summary: Summary of the knowledge
            context: Original message context
            
        Returns:
            Dict with 'category' and 'topic', or None if classification fails
        """
        if not self.api_key:
            # Fallback: create new category
            return {
                "category": "未分类",
                "topic": term
            }
        
        try:
            prompt = f"""根据以下信息，决定这个知识应该归类到哪个主题：

术语：{term}
知识简介：{knowledge_summary}
原始语境：{context}

现有主题分类：
- 舞萌DX：音乐游戏相关
- 原神：原神游戏相关
- 明日方舟：方舟游戏相关
- 星穹铁道：崩坏星穹铁道相关
- 动漫：动漫角色、作品
- 音乐：歌手、歌曲
- 其他：不属于以上分类

要求：
1. 分析这个术语最可能属于哪个主题
2. 输出格式：分类名|完整主题名
3. 如果不确定，选择"其他"

示例：
输入：迪拉熊 / 舞萌游戏中的角色 / 看着迪拉熊很享受
输出：舞萌DX|迪拉熊（舞萌DX）

输入：白系 / 音乐游戏曲目 / 白系终于鸟加了
输出：舞萌DX|白系（舞萌DX）

输入：胡桃 / 原神角色 / 胡桃是我老婆
输出：原神|胡桃（原神）

现在分析："""
            
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 50,
                "temperature": 0.3
            }
            
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(self.base_url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            output = result["choices"][0]["message"]["content"].strip()
            
            # Parse output: "category|topic"
            if "|" in output:
                category, topic = output.split("|", 1)
                classification = {
                    "category": category.strip(),
                    "topic": topic.strip()
                }
                logger.info(f"[AUTO-LEARN] LLM classified '{term}' as: {classification['category']}")
                return classification
            else:
                # Fallback
                return {
                    "category": "其他",
                    "topic": term
                }
            
        except Exception as e:
            logger.error(f"[AUTO-LEARN] LLM classification failed: {e}")
            return {
                "category": "未分类",
                "topic": term
            }
    
    def _is_knowledge_irrelevant(self, term: str, knowledge_summary: str) -> bool:
        """检查搜索到的知识是否与术语明显无关
        
        Args:
            term: 术语
            knowledge_summary: 知识总结
            
        Returns:
            True if knowledge seems irrelevant
        """
        # 如果知识总结中完全没有提到这个术语，可能是无关结果
        if term not in knowledge_summary:
            logger.debug(f"Term '{term}' not found in knowledge summary")
            return True
        
        # 如果总结中含有明显的“不知道”、“没有说”等，说明没找到相关信息
        irrelevant_indicators = [
            "没直接说",
            "没有说",
            "不知道",
            "没有直接提到",
            "没找到",
            "不确定",
            "YouTube帮助",  # 特别针对YouTube help pages
            "Google Help",
        ]
        
        for indicator in irrelevant_indicators:
            if indicator in knowledge_summary:
                logger.debug(f"Found irrelevant indicator: {indicator}")
                return True
        
        return False
    
    def _fallback_extract_terms(self, message: str) -> List[str]:
        """Fallback term extraction using regex (when LLM unavailable).
        
        Args:
            message: Message content
            
        Returns:
            List of potential terms
        """
        matches = self.term_pattern.findall(message)
        
        common_words = {
            "终于", "已经", "现在", "今天", "昨天", "明天", "不过", "但是", "所以",
            "什么", "怎么", "这个", "那个", "可以", "不行", "没有", "知道", "觉得",
            "感觉", "应该", "肯定", "确实", "真的", "好像", "还是", "就是", "而且",
            "没事", "光是", "看着", "很", "也", "了", "享受"
        }
        
        return [m for m in matches if m not in common_words]
    
    def _detect_game_context(self, message: str) -> Optional[str]:
        """Detect which game the message is about.
        
        Args:
            message: Message content
            
        Returns:
            Game name if detected, None otherwise
        """
        message_lower = message.lower()
        
        # Check each game's keywords
        for game_name, keywords in self.game_keywords.items():
            # Check if any game keyword appears in message
            if any(kw in message_lower for kw in keywords):
                return game_name
        
        # Also use existing topic detection
        topic_info = detect_topic(message)
        if topic_info:
            keyword, topic_name, search_query = topic_info
            # Map topic_name to our game names
            if "舞萌" in topic_name:
                return "舞萌"
            elif "原神" in topic_name:
                return "原神"
            elif "方舟" in topic_name:
                return "方舟"
            elif "星穹铁道" in topic_name:
                return "星穹铁道"
            else:
                return topic_name
        
        return None
    
    def _extract_potential_terms(self, message: str, game_name: str) -> list[str]:
        """Extract potential game terms from message.
        
        Args:
            message: Message content
            game_name: Detected game name
            
        Returns:
            List of potential terms
        """
        # Find all Chinese terms (2-4 characters)
        matches = self.term_pattern.findall(message)
        
        # Filter out common words and game name itself
        common_words = {
            "终于", "已经", "现在", "今天", "昨天", "明天", "不过", "但是", "所以",
            "什么", "怎么", "这个", "那个", "可以", "不行", "没有", "知道", "觉得",
            "感觉", "应该", "肯定", "确实", "真的", "好像", "还是", "就是", "而且",
            game_name
        }
        
        potential_terms = []
        for term in matches:
            # Skip common words
            if term in common_words:
                continue
            
            # Skip if contains numbers
            if any(c.isdigit() for c in term):
                continue
            
            # Skip game keywords themselves
            if game_name in self.game_keywords and term in self.game_keywords[game_name]:
                continue
            
            potential_terms.append(term)
        
        # Remove duplicates while preserving order
        seen = set()
        unique_terms = []
        for term in potential_terms:
            if term not in seen:
                seen.add(term)
                unique_terms.append(term)
        
        logger.debug(f"[AUTO-LEARN] Extracted potential terms: {unique_terms}")
        return unique_terms
    
    def clear_learned_cache(self):
        """Clear the learned terms cache (for testing)."""
        self._learned_terms.clear()
        logger.info("[AUTO-LEARN] Cleared learned terms cache")


# Global instance
_auto_learner: Optional[AutoKnowledgeLearner] = None


def get_auto_learner(mongo_manager=None, knowledge_router=None) -> AutoKnowledgeLearner:
    """获取或创建全局 auto learner 实例.
    
    Args:
        mongo_manager: MongoDB manager instance
        knowledge_router: Knowledge router for saving with guild_id
        
    Returns:
        AutoKnowledgeLearner instance
    """
    global _auto_learner
    if _auto_learner is None:
        _auto_learner = AutoKnowledgeLearner(
            mongo_manager=mongo_manager,
            knowledge_router=knowledge_router
        )
        logger.info("Auto Knowledge Learner initialized")
    return _auto_learner
