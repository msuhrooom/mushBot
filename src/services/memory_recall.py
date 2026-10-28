"""Relevant memory recall for chat planning.

职责
----
在 BrainPlanner 决策之前，为当前说话的用户主动召回相关的历史记忆片段。
检索结果注入到 AgentContext.memory_snippets，由 PromptBuilder 拼入 prompt，
让 Bot 可以自然地提及过去的对话（"你上次说过 xxx"）。

检索流程
--------
    1. 从 STM（内存缓存）和 LTM（MongoDB）加载当前用户的所有记忆
    2. 过滤含隐私信息的记忆条目（电话、微信、地址等）
    3. 对每条记忆用关键词重叠度评分，加上重要性 / 时效性 / 频道相关性加成
    4. 按分值降序排列，返回前 N 条的文本

隐私保护
--------
包含电话号码、微信号、真实地址、身份证号等敏感信息的记忆条目
在评分前就被过滤掉，永远不会出现在 prompt 里。
这是预防性措施；理想情况下 MemoryManager 在记录时就应拒绝这类内容。

模块级函数（内部工具）
----------------------
_terms(text)   - 对文本做简单中英文分词，用于关键词匹配
_same_id(a, b) - 安全地比较两个可能为 None 的数值 ID
_as_datetime   - 安全地将任意值转为 datetime（fallback 为 utcnow）
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import re
from typing import Any, Optional

from services.memory_manager import Memory, MemoryManager, MemoryType

logger = logging.getLogger("memory_recall")


# ---------------------------------------------------------------------------
# 隐私过滤关键词
# ---------------------------------------------------------------------------

# 包含任意一项的记忆条目会被直接丢弃，不参与评分和返回
PRIVATE_MARKERS = (
    "手机号",
    "电话",
    "微信",
    "qq",
    "地址",
    "住址",
    "身份证",
    "密码",
    "真实姓名",
    "学校",
    "班级",
    "生日",
)


# ---------------------------------------------------------------------------
# 内部数据结构
# ---------------------------------------------------------------------------

@dataclass
class ScoredMemory:
    """带评分的记忆条目，仅在排序过程中使用，不对外暴露。"""
    score: float   # 综合分值，越高越相关
    text: str      # 记忆的原始文本内容


# ---------------------------------------------------------------------------
# 主类
# ---------------------------------------------------------------------------

class MemoryRecallService:
    """确定性关键词评分的记忆检索服务。

    "确定性"的含义
    --------------
    检索结果完全由评分公式决定，不调用 LLM，也没有随机性。
    相同的 query 和相同的记忆集合，每次结果一致，便于测试和 debug。

    评分公式（单条记忆）
    --------------------
        score  = 关键词重叠数 × 4.0          # 相关性主项
                 + 记忆重要性（1–5）          # MemoryManager 写入时评级
                 + 同 guild 加成（+2.0）      # 跨服同名用户的记忆优先级低
                 + 同 channel 加成（+1.0）    # 同频道的记忆更贴近当前话题
                 + 时效加成（0.0–2.0，48小时内线性衰减）

    为什么不用向量检索？
    --------------------
    - 当前场景记忆量小（每用户上限几十条），关键词匹配已经够用
    - 无需嵌入模型，延迟更低
    - 结果可解释，调试方便
    - 向量检索可作为未来升级方向（高重要性 + 高频用户）
    """

    def __init__(self, memory_manager: MemoryManager) -> None:
        """
        Args:
            memory_manager: 持有 STM 缓存和 MongoDB 连接的底层记忆管理器。
        """
        self.memory_manager = memory_manager

    async def retrieve(
        self,
        query: str,
        user_id: int,
        guild_id: Optional[int],
        channel_id: Optional[int],
        *,
        limit: int = 3,
    ) -> list[str]:
        """检索与当前消息最相关的记忆片段列表。

        Args:
            query:      当前消息的正文（已剥离 @ 前缀），作为检索 query。
            user_id:    消息发送者的 Discord user ID，只检索该用户的记忆。
            guild_id:   消息所在的 guild ID，用于评分中的「同 guild 加成」。
            channel_id: 消息所在的 channel ID，用于评分中的「同 channel 加成」。
            limit:      最多返回几条记忆，默认 3（由 Config.memory_recall_limit 控制）。

        Returns:
            按评分降序的记忆文本列表，长度 ≤ limit；query 为空或 limit ≤ 0 时返回 []。
        """
        # 快速退出：空 query 或 limit 无效
        if limit <= 0 or not query.strip():
            return []

        # 加载候选集：STM（内存）+ LTM（MongoDB）
        memories = await self._candidate_memories(user_id)

        # 将 query 分词成 set，用于 O(1) 交集计算
        query_terms = set(_terms(query))
        scored: list[ScoredMemory] = []

        for memory in memories:
            # 隐私过滤：含敏感信息的记忆直接跳过
            if self._is_private(memory.content):
                continue

            score = self._score_memory(memory, query_terms, guild_id, channel_id)
            if score <= 0:
                # 没有任何关键词重叠，说明与当前话题无关，不纳入候选
                continue
            scored.append(ScoredMemory(score=score, text=memory.content))

        # 主排序：分值高的优先；次排序：文本字母序（保证同分时结果稳定）
        scored.sort(key=lambda item: (-item.score, item.text.lower()))
        return [item.text for item in scored[:limit]]

    async def _candidate_memories(self, user_id: int) -> list[Memory]:
        """加载指定用户的所有候选记忆（STM + LTM）。

        STM（Short-Term Memory）：
            存在 MemoryManager._stm_cache 的内存字典里，访问为 O(1)，
            通常是当次会话或最近几小时内产生的记忆。

        LTM（Long-Term Memory）：
            存在 MongoDB 里，通过 MongoDBManager.get_memories 异步查询。
            MongoDB 未连接时静默跳过，不影响 STM 路径。

        Args:
            user_id: 目标用户的 Discord ID。

        Returns:
            Memory 对象列表，可能为空（新用户 / 数据库不可用）。
        """
        memories: list[Memory] = []

        # 先加 STM（内存，速度快）
        memories.extend(self.memory_manager._stm_cache.get(user_id, []))

        # 再加 LTM（MongoDB，可能较慢）
        mongo = self.memory_manager.mongo
        if mongo and mongo.enabled:
            try:
                docs = await mongo.get_memories(
                    user_id=user_id,
                    memory_type=MemoryType.LONG_TERM.value,
                    limit=self.memory_manager.MAX_LTM_PER_USER,
                )
                for doc in docs:
                    memories.append(
                        Memory(
                            user_id=user_id,
                            content=doc.get("content", ""),
                            memory_type=MemoryType.LONG_TERM,
                            importance=int(doc.get("importance", 1)),
                            context=doc.get("context", {}),
                            created_at=doc.get("created_at", datetime.utcnow()),
                        )
                    )
            except Exception as exc:
                # MongoDB 查询失败时只 warning，STM 结果仍然可用
                logger.warning("Failed to load long-term memories for %s: %s", user_id, exc)

        return memories

    def _score_memory(
        self,
        memory: Memory,
        query_terms: set[str],
        guild_id: Optional[int],
        channel_id: Optional[int],
    ) -> float:
        """计算单条记忆与当前 query 的综合相关度评分。

        评分维度说明
        ------------
        关键词重叠（权重最高）：
            将记忆内容同样分词，计算与 query_terms 的交集大小，
            每个重叠词 +4.0 分。没有重叠则返回 0.0（完全不相关）。

        重要性（1–5）：
            由 MemoryManager 在记录时赋予，反映记忆的"值得记住"程度。

        位置加成：
            同 guild +2.0（相同服务器，可能有相同话题背景）
            同 channel +1.0（同频道，话题更具体）

        时效加成（0.0–2.0，线性衰减）：
            0 小时内 → +2.0
            24 小时  → +1.0
            48 小时  → +0.0
            超过 48 小时不再衰减（不变成负数）

        Args:
            memory:       待评分的记忆条目。
            query_terms:  query 的分词集合（set，O(1) 交集）。
            guild_id:     当前消息的 guild ID。
            channel_id:   当前消息的 channel ID。

        Returns:
            float，>0 表示相关（会被纳入候选），=0 或 <0 表示无关（被丢弃）。
        """
        content_terms = set(_terms(memory.content))
        overlap = len(query_terms & content_terms)   # 关键词重叠数

        # 没有任何关键词重叠 → 直接返回 0，不进入候选
        if query_terms and overlap == 0:
            return 0.0

        score = overlap * 4.0          # 关键词相关性（主要权重）
        score += float(memory.importance)  # 重要性加成（1–5）

        # 位置相关性加成
        context = memory.context or {}
        if _same_id(context.get("guild_id"), guild_id):
            score += 2.0   # 同服务器加成
        if _same_id(context.get("channel_id"), channel_id):
            score += 1.0   # 同频道加成

        # 时效性加成：记忆越新越加分，48 小时后加成归零
        age_hours = max(
            0.0,
            (datetime.utcnow() - _as_datetime(memory.created_at)).total_seconds() / 3600
        )
        # 线性映射：0h → +2.0, 24h → +1.0, 48h → +0.0
        score += max(0.0, 2.0 - min(age_hours, 48.0) / 24.0)

        return score

    @staticmethod
    def _is_private(text: str) -> bool:
        """判断一条记忆文本是否包含隐私敏感信息。

        三重检测：
        1. 关键词匹配（PRIVATE_MARKERS）：如 "手机号"、"微信" 等
        2. 中国大陆手机号正则：\\b1[3-9]\\d{9}\\b
        3. QQ 邮箱正则：\\b\\d{5,}@qq\\.com\\b

        返回 True 表示包含敏感信息，应当丢弃此条记忆。
        """
        lowered = text.lower()

        # 检测隐私关键词
        if any(marker.lower() in lowered for marker in PRIVATE_MARKERS):
            return True

        # 检测中国大陆手机号（11位，1开头，第二位3-9）
        if re.search(r"\b1[3-9]\d{9}\b", text):
            return True

        # 检测 QQ 邮箱（纯数字账号@qq.com）
        return bool(re.search(r"\b\d{5,}@qq\.com\b", lowered))


# ---------------------------------------------------------------------------
# 模块级工具函数
# ---------------------------------------------------------------------------

def _terms(text: str) -> list[str]:
    """对文本做简单中英文分词，返回所有有效词条。

    分词策略
    --------
    英文/数字/常见符号：
        正则 [a-z0-9_!+#.-]+ 匹配连续的字母数字串
        例："DeepSeek-V3" → ["deepseek", "v3"]

    中文：
        按连续汉字段切分，取 2–5 字的 n-gram 子串
        例："今天舞萌有活动" → ["今天", "天舞", "舞萌", "萌有", "今天舞", ...]
        单个汉字（len < 2）忽略（单字无区分度）

    为什么用 n-gram 而不是词典分词？
    --------------------------------
    避免引入 jieba 等外部依赖，且 n-gram 对聊天短句的匹配效果已经足够。

    Args:
        text: 待分词的原始文本。

    Returns:
        词条列表（小写，可能有重复）。
    """
    lowered = text.lower()

    # 英文/数字词条
    terms = re.findall(r"[a-z0-9_!+#.-]+", lowered)

    # 中文 n-gram（2 ≤ n ≤ 5）
    for span in re.findall(r"[一-鿿]+", lowered):
        if len(span) < 2:
            continue   # 单个汉字跳过
        for size in range(2, min(6, len(span)) + 1):    # n = 2, 3, 4, 5
            terms.extend(span[i : i + size] for i in range(0, len(span) - size + 1))

    return terms


def _same_id(left: Any, right: Optional[int]) -> bool:
    """安全地比较两个 ID 是否相等，容忍 None 和不同数值类型。

    记忆的 context 字段从 MongoDB 读出来时可能是 str 或 float（BSON 精度问题），
    Discord ID 是 int，直接 == 比较容易出现类型不匹配的静默 False。

    Args:
        left:  记忆 context 里存的 ID（类型不确定）。
        right: 当前消息的 ID（int 或 None）。

    Returns:
        True 仅当两者都非 None 且 int(left) == int(right)。
    """
    if left is None or right is None:
        return False
    try:
        return int(left) == int(right)
    except (TypeError, ValueError):
        return False


def _as_datetime(value: Any) -> datetime:
    """安全地将任意值转换为 datetime 对象。

    Memory.created_at 从 MongoDB 读出时是 datetime，从 STM 缓存读出时也应为 datetime，
    但为了防御性处理（如数据库字段类型变更），对非 datetime 值 fallback 到 utcnow。

    Args:
        value: 待转换的值，预期为 datetime 但不做强制类型要求。

    Returns:
        datetime 对象；非 datetime 类型时返回 datetime.utcnow()。
    """
    return value if isinstance(value, datetime) else datetime.utcnow()
