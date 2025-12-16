"""Knowledge Searcher - Searches web and extracts knowledge using LLM."""

import os
import httpx
import json
import logging
import re
from typing import Optional
from dataclasses import dataclass
from duckduckgo_search import DDGS
from googlesearch import search as google_search
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """A single search result."""
    title: str
    snippet: str
    url: str


@dataclass
class Knowledge:
    """Extracted and summarized knowledge."""
    topic: str
    summary: str
    sources: list[str]
    raw_results: list[SearchResult]


class KnowledgeSearcher:
    """Searches web for knowledge and extracts key information using LLM.
    
    This component:
    1. Searches DuckDuckGo for topic keywords
    2. Collects search results
    3. Uses LLM to extract and summarize key information
    4. Returns structured knowledge ready for storage
    """
    
    def __init__(self, api_key: Optional[str] = None, base_url: str = "https://api.deepseek.com/v1/chat/completions", mongo_manager=None, guild_id: Optional[int] = None):
        """Initialize the knowledge searcher.
        
        Args:
            api_key: DeepSeek API key (defaults to env var)
            base_url: LLM API endpoint
            mongo_manager: MongoDB manager for accessing game context
            guild_id: Optional guild ID for server-specific knowledge
        """
        self.api_key = api_key or os.getenv("DEEPSEEK_API_KEY")
        self.base_url = base_url
        self.mongo = mongo_manager
        self.guild_id = guild_id
        
        if not self.api_key:
            logger.warning("DEEPSEEK_API_KEY not set, summarization will fail")
    
    def search_moegirl_api(self, query: str, max_results: int = 5, retries: int = 2) -> list[SearchResult]:
        """Search using Moegirl MediaWiki API (fastest, most reliable for game content).
        
        Args:
            query: Search query
            max_results: Maximum number of results
            retries: Number of retry attempts
            
        Returns:
            List of SearchResult objects
        """
        logger.info(f"🌸 [1/3] Trying Moegirl API: {query}")
        
        api_url = "https://zh.moegirl.org.cn/api.php"
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": max_results,
            "format": "json",
            "utf8": 1
        }
        
        for attempt in range(retries):
            try:
                headers = {
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "application/json",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
                }
                
                with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
                    response = client.get(api_url, params=params)
                    response.raise_for_status()
                    data = response.json()
                
                results = []
                for item in data.get("query", {}).get("search", []):
                    title = item["title"]
                    # 清理 HTML 标签
                    snippet = re.sub(r'<.*?>', '', item.get("snippet", ""))
                    url = f"https://zh.moegirl.org.cn/{title.replace(' ', '_')}"
                    
                    results.append(SearchResult(
                        title=title,
                        snippet=snippet,
                        url=url
                    ))
                
                if results:
                    logger.info(f"✅ Moegirl API found {len(results)} results")
                    return results
                else:
                    logger.info("❌ Moegirl API: no results")
                    return []
                    
            except Exception as e:
                if attempt < retries - 1:
                    logger.debug(f"Moegirl API attempt {attempt + 1} failed: {e}, retrying...")
                    continue
                else:
                    logger.warning(f"❌ Moegirl API failed after {retries} attempts: {e}")
                    return []
    
    def search_with_google(self, query: str, max_results: int = 5, site: Optional[str] = None) -> list[SearchResult]:
        """Search using googlesearch-python (good quality, but slower).
        
        Args:
            query: Search query
            max_results: Maximum number of results
            site: Optional site to restrict search (e.g., "zh.moegirl.org.cn")
            
        Returns:
            List of SearchResult objects
        """
        try:
            search_query = f"site:{site} {query}" if site else query
            logger.info(f"🔍 [2/3] Trying Google search: {search_query}")
            
            urls = list(google_search(search_query, num_results=max_results, sleep_interval=1, advanced=True))
            
            results = []
            for item in urls:
                # googlesearch returns SearchResult objects with url, title, description
                results.append(SearchResult(
                    title=item.title or "",
                    snippet=item.description or "",
                    url=item.url
                ))
            
            if results:
                logger.info(f"✅ Google search found {len(results)} results")
            else:
                logger.info("❌ Google search: no results")
            
            return results
            
        except Exception as e:
            logger.warning(f"❌ Google search failed: {e}")
            return []
    
    def search_topic(self, query: str, max_results: int = 5, game_contexts: Optional[list[str]] = None) -> list[SearchResult]:
        """Search for a topic using multiple methods with fallback.
        
        Search order:
        1. Moegirl MediaWiki API (fast, reliable for game content)
        2. Google search (good quality, slower)
        3. DuckDuckGo (fallback)
        
        Args:
            query: Search query
            max_results: Maximum number of results to return
            game_contexts: Optional list of game names to try as context (e.g., ["舞萌", "hades2"])
            
        Returns:
            List of SearchResult objects
        """
        try:
            all_results = []
            
            # Method 1: Try Moegirl API first (fastest)
            moegirl_results = self.search_moegirl_api(query, max_results)
            if len(moegirl_results) >= 2:
                logger.info(f"✅ Using Moegirl API results")
                return moegirl_results
            all_results.extend(moegirl_results)
            
            # Method 2: Try Google search on Moegirl
            google_results = self.search_with_google(query, max_results, site="zh.moegirl.org.cn")
            if len(google_results) >= 2:
                logger.info(f"✅ Using Google search results")
                return google_results
            all_results.extend(google_results)
            
            # If we have some results from Moegirl/Google, return them
            if len(all_results) >= 2:
                logger.info(f"✅ Using combined Moegirl+Google results: {len(all_results)}")
                return all_results[:max_results]
            
            # Method 3: Fallback to DuckDuckGo with site restrictions
            logger.info(f"⚠️ [3/3] Falling back to DuckDuckGo")
            
            # 优先搜索中文网站（萌娘百科、bilibili、知乎、百度百科）
            chinese_sites = ['zh.moegirl.org.cn', 'bilibili.com', 'zhihu.com', 'baike.baidu.com']
            
            for site in chinese_sites:
                site_query = f"site:{site} {query}"
                if game_contexts:
                    site_query = f"site:{site} {game_contexts[0]} {query}"
                
                logger.info(f"🔍 Trying Chinese site: {site_query}")
                
                try:
                    ddgs = DDGS()
                    results = ddgs.text(site_query, max_results=2)
                    
                    for result in results:
                        all_results.append(SearchResult(
                            title=result.get('title', ''),
                            snippet=result.get('body', ''),
                            url=result.get('href', '')
                        ))
                    
                    if len(all_results) >= 3:
                        logger.info(f"✅ Found {len(all_results)} results from Chinese sites")
                        return all_results[:max_results]
                except Exception as e:
                    logger.debug(f"Search on {site} failed: {e}")
                    continue
            
            # 如果中文网站没找到足够，再尝试带游戏上下文搜索
            if len(all_results) < 2 and game_contexts:
                logger.info(f"🔍 Searching with game contexts: {game_contexts}")
                
                for game_name in game_contexts:
                    context_query = f"{game_name} {query}"
                    logger.info(f"🔍 Trying: {context_query}")
                    
                    try:
                        ddgs = DDGS()
                        results = ddgs.text(context_query, max_results=max_results)
                        
                        for result in results:
                            all_results.append(SearchResult(
                                title=result.get('title', ''),
                                snippet=result.get('body', ''),
                                url=result.get('href', '')
                            ))
                        
                        if len(all_results) >= 2:
                            logger.info(f"✅ Found {len(all_results)} results with context '{game_name}'")
                            break
                    except Exception as e:
                        logger.warning(f"Search with context '{game_name}' failed: {e}")
                        continue
            
            # 最后才尝试普通搜索
            if not all_results:
                logger.info(f"🔍 Fallback to general search: {query}")
                ddgs = DDGS()
                results = ddgs.text(query, max_results=max_results)
                
                for result in results:
                    all_results.append(SearchResult(
                        title=result.get('title', ''),
                        snippet=result.get('body', ''),
                        url=result.get('href', '')
                    ))
            
            logger.info(f"✅ Found {len(all_results)} total results")
            return all_results[:max_results]
            
        except Exception as e:
            logger.error(f"Search failed: {e}")
            return []
    
    def extract_knowledge(self, topic: str, search_results: list[SearchResult]) -> Optional[Knowledge]:
        """Extract and summarize knowledge from search results using LLM.
        
        Args:
            topic: The topic being researched
            search_results: List of search results
            
        Returns:
            Knowledge object with summary, or None if extraction fails
        """
        if not search_results:
            logger.warning("No search results to extract knowledge from")
            return None
        
        if not self.api_key:
            logger.error("Cannot extract knowledge without API key")
            return None
        
        try:
            # Format search results for LLM
            results_text = "\n\n".join([
                f"【{i+1}】{r.title}\n{r.snippet}\n来源: {r.url}"
                for i, r in enumerate(search_results)
            ])
            
            # Prompt for knowledge extraction
            prompt = f"""从以下搜索结果中提取关于「{topic}」的关键信息：

{results_text}

要求：
1. 只提取事实性信息，不要主观评价
2. 信息要准确、简洁
3. 100字以内
4. 用群友的口吻说话，不要太正式
5. 如果是游戏，重点说清楚是什么类型、什么玩法

直接输出总结，不要前缀。"""

            logger.info(f"📝 Extracting knowledge with LLM...")
            
            # Call LLM
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": "deepseek-chat",
                "messages": [
                    {"role": "user", "content": prompt}
                ],
                "max_tokens": 200,
                "temperature": 0.3
            }
            
            with httpx.Client(timeout=30.0) as client:
                response = client.post(self.base_url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            summary = result["choices"][0]["message"]["content"].strip()
            sources = [r.url for r in search_results]
            
            logger.info(f"✅ Knowledge extracted: {summary[:50]}...")
            
            return Knowledge(
                topic=topic,
                summary=summary,
                sources=sources,
                raw_results=search_results
            )
            
        except Exception as e:
            logger.error(f"Knowledge extraction failed: {e}")
            return None
    
    async def learn_topic(self, topic: str, max_results: int = 5) -> Optional[Knowledge]:
        """Search and learn about a topic (convenience method).
        
        Args:
            topic: Topic to learn about
            max_results: Max search results
            
        Returns:
            Knowledge object, or None if learning fails
        """
        logger.info(f"🧠 Learning about: {topic}")
        
        # Get recent game contexts from MongoDB
        game_contexts = []
        if self.mongo and self.mongo.enabled:
            try:
                game_contexts = await self.mongo.get_recent_game_categories(limit=2, guild_id=self.guild_id)
                if game_contexts:
                    logger.info(f"🎮 Using recent game contexts: {game_contexts} (guild_id: {self.guild_id})")
            except Exception as e:
                logger.warning(f"Failed to get game contexts: {e}")
        
        # Step 1: Search with game context
        search_results = self.search_topic(topic, max_results, game_contexts=game_contexts)
        if not search_results:
            logger.warning(f"❌ No search results for: {topic}")
            return None
        
        # Step 2: Extract knowledge
        knowledge = self.extract_knowledge(topic, search_results)
        if not knowledge:
            logger.warning(f"❌ Failed to extract knowledge for: {topic}")
            return None
        
        logger.info(f"✅ Successfully learned about: {topic}")
        return knowledge
