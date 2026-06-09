"""Guild lore service built on top of Knowledge v2.

Lore is server-local shared context: jokes, nicknames, conventions, and
community-specific meanings. It is intentionally stored as approved Knowledge v2
entries or candidates instead of personal memory.

扫描管道升级（v2）
------------------
原版仅靠"频次 >= N"过滤，存在以下问题：
  1. 个人口头禅（一个人说了 N 次）误报
  2. 纯中文词组基本扫不到（缺乏标注时）
  3. 候选摘要没有含义，管理员审核困难

v2 改进：
  1. 用户多样性过滤：同一词条必须由 ≥ min_users 个不同用户使用过
  2. 更多匹配模式：新增 【】 方括号、"" 弯引号
  3. 定义提取：二次扫描已知候选词，从"XX 就是/是指..."句式提取含义
  4. 可选 LLM 验证：频次过滤后对 top 候选做一次批量语义分类
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from services.knowledge_v2 import (
    CandidateStatus,
    KnowledgeAutoAction,
    KnowledgeCandidate,
    KnowledgeCandidateRepository,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgeEntryRepository,
    KnowledgeRiskLevel,
    KnowledgeScope,
    KnowledgeService,
)

logger = logging.getLogger("lore_service")


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

LORE_CATEGORY = "lore"
MANUAL_LORE_SOURCE = "manual_lore"
APPROVED_LORE_SOURCE = "approved_lore_candidate"
SCAN_LORE_SOURCE = "lore_scan"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class LoreScanMessage:
    """扫描时的消息快照。"""
    content: str
    author_id: Optional[int] = None
    message_id: Optional[int] = None
    channel_id: Optional[int] = None
    created_at: Optional[datetime] = None


@dataclass
class LoreScanResult:
    """一次 lore 扫描的统计结果。"""
    scanned_messages: int = 0
    considered_messages: int = 0
    candidate_terms: int = 0
    created_candidates: list[KnowledgeCandidate] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)
    skipped_pending: list[str] = field(default_factory=list)
    llm_verified: int = 0      # LLM 判断为"是 lore"并写入的候选数
    llm_filtered: list[str] = field(default_factory=list)  # LLM 判断为"非 lore"而过滤掉的词条


# ---------------------------------------------------------------------------
# 正则常量
# ---------------------------------------------------------------------------

_SCAN_PRIVACY_MARKERS = (
    "真实姓名", "手机号", "电话", "微信", "qq",
    "地址", "住址", "学校", "班级", "身份证", "密码", "私聊",
)

_SCAN_STOP_TERMS = {
    # ---- 时间词 ----
    "今天", "昨天", "明天", "现在", "以前", "以后", "之前", "之后", "最近",
    "平时", "平常", "当时", "那时", "此时", "同时",
    # ---- 频率/程度副词 ----
    "一直", "总是", "经常", "有时", "偶尔", "忽然", "突然", "终于",
    "刚刚", "刚才", "刚好", "恰好", "正好", "马上", "立刻", "已经",
    "非常", "特别", "十分", "格外", "尤其", "确实", "其实", "果然",
    "居然", "竟然", "毕竟", "到底", "究竟",
    # ---- 代词/指示词 ----
    "这个", "那个", "这些", "那些", "这么", "那么", "如何", "怎样",
    "什么", "怎么", "为何", "为啥", "哪个", "哪些", "哪里", "哪边",
    "大家", "你们", "我们", "他们", "她们", "它们", "自己", "别人",
    "他人", "某人", "某个", "某些", "各种", "其他", "其余", "你觉得",
    # ---- 方位/位置 ----
    "这里", "那里", "这边", "那边", "里面", "外面", "上面", "下面",
    "左边", "右边", "前面", "后面", "中间", "周围",
    # ---- 连接词/逻辑词 ----
    "因为", "所以", "但是", "虽然", "如果", "虽说", "然后", "而且",
    "不过", "还是", "或者", "以及", "并且", "况且", "何况", "即使",
    "除非", "无论", "尽管", "哪怕", "只要", "因此", "于是", "从而",
    # ---- 常用动词/形容词 ----
    "觉得", "感觉", "知道", "明白", "清楚", "理解", "认为",
    "应该", "可能", "需要", "想要", "希望", "打算", "准备", "决定",
    "发现", "看看", "听说", "感受", "体验", "想到", "想起",
    "可以", "不行", "不能", "不是", "没有", "没啥", "没事",
    "好像", "真的", "假的", "只是", "就是", "这样", "那样",
    # ---- 常见应答/口语 ----
    "好的", "好吧", "好嘛", "对的", "不对", "不要", "不用",
    "谢谢", "谢了", "嗯嗯", "哦哦", "哇哦", "哇塞", "哈哈",
    "一起", "一下", "一点", "一些", "有些", "有点", "很多", "太多",
    "好多", "一般", "随便", "随意", "不知", "大概", "差不多",
    # ---- 感叹词/通用网络用语（全平台通用，非本群专属）----
    "卧槽", "我靠", "我去", "我草", "艹了", "操了", "天哪", "我的天",
    # ---- 常见反应词（高频但不是 lore）----
    "好看", "好玩", "好吃", "好笑", "好烦", "好怪", "好难", "好棒",
    "可爱", "好可爱", "太可爱", "有趣", "无聊", "好用", "好懂",
    "太好", "太棒", "太强", "太对", "不太", "还好", "就好", "也好",
    "太帅", "帅气", "好帅", "好萌", "好酷",
    # ---- 常见名词（通用，非 lore）----
    "时候", "方法", "方式", "原因", "结果", "情况", "问题", "事情",
    "东西", "地方", "内容", "方面", "关系", "工具", "消息", "信息",
    "天气", "心情", "表情包", "有人", "如何", "怎么办", "等等",
    "好久", "一会", "一下", "多少", "几个", "一个", "两个", "三个",
    # ---- 通用媒体/平台词（描述性词汇，非群专属）----
    "视频", "音频", "图片", "文件", "直播", "录屏", "截图",
    # ---- 常见 2 字碎片（问句/否定/句式片段）----
    "是什", "是啥", "有没", "有没有", "为什", "么是", "不是", "到底",
    "还是", "那就", "就行", "就好", "行了", "好了", "对了",
    "是不", "么样", "咋样", "咋了", "咋的", "啥了", "完了",
    # ---- 3 字停止词（normalize 后仍为 3 字的常见短语）----
    "不知道", "没关系", "无所谓", "为什么", "不一样", "这样子", "那样子",
    "怎么说", "随便说", "感觉是", "觉得是", "确实是", "应该是", "大概是",
    "该怎么", "知道了", "明白了", "好的好", "谢谢大", "天气真",
    # ---- bot/平台 ----
    "菇菇", "机器人", "mushbot", "discord", "http", "https", "www",
}

# 强信号：消息里明确标注了某词是梗/外号/引用词
_STRONG_LORE_PATTERNS = (
    # “XX（这个）是梗/黑话/外号/称呼/lore”
    r"([一-鿿A-Za-z0-9_!+#.-]{2,12}?)(?:这个|这|是)?(?:梗|黑话|外号|称呼|lore)",
    # “叫做/称为/外号是 XX”
    # 注意：叫做 必须排在 叫 前面，否则 “叫做XX” 会被 “叫” 先匹配，捕获 “做XX”
    # (?=[^\\w]|$)：前视断言，要求词条后跟非词字符或句末，不贪婪匹配最短合法词条
    r"(?:叫做|叫|称为|外号是|简称是|简称|缩写是)([一-鿿A-Za-z0-9_!+#.-]{2,12}?)(?=[^\w]|$)",
    # 「XX」『XX』《XX》“XX”（直角引号/书名号/英文双引号）
    r'[「『《"]([一-鿿A-Za-z0-9_!+#.-]{2,12})[」』》"]',
    # 【XX】[XX]（方括号，v2 新增）
    r"[【\[]([一-鿿A-Za-z0-9_!+#.-]{2,12})[】\]]",
    # “XX”（弯引号，v2 新增；\uXXXX 转义避免弯引号作 Python 字符串分隔符）
    "[\u201c\u201d\u2018\u2019]([一-鿿A-Za-z0-9_!+#.-]{2,12})[\u201c\u201d\u2018\u2019]",
)

# 定义提取：匹配 "X 就是/是指/的意思是 Y" 句式
# group 1 使用非贪婪量词 {2,12}? 避免把连接词（就/是）一起吃进去
_DEFINITION_RE = re.compile(
    r"([一-鿿A-Za-z0-9_!+#.-]{2,12}?)"       # group 1: 被定义词（非贪婪）
    r"\s*(?:就是|是指|是|的意思是|的意思就是|指的是|就叫做|就叫)\s*"
    r"([^\n，。！？]{4,60})"                   # group 2: 含义（4-60字）
)
# ---------------------------------------------------------------------------
# LoreService
# ---------------------------------------------------------------------------

class LoreService:
    """Manage guild-scoped lore entries and lore candidates."""

    def __init__(
        self,
        *,
        entry_repository: KnowledgeEntryRepository,
        candidate_repository: KnowledgeCandidateRepository,
        knowledge_service: KnowledgeService,
        llm_client=None,   # Optional[LLMClient]；持有引用，类型不强依赖避免循环 import
    ) -> None:
        self.entries = entry_repository
        self.candidates = candidate_repository
        self.knowledge_service = knowledge_service
        self.llm_client = llm_client

    # ------------------------------------------------------------------
    # 手动 CRUD
    # ------------------------------------------------------------------

    async def add_lore(
        self,
        keyword: str,
        content: str,
        guild_id: Optional[int],
        created_by: Optional[int],
        aliases: Optional[list[str]] = None,
        source_message: Optional[str] = None,
    ) -> KnowledgeEntry:
        """Create an approved guild lore entry, or return an existing duplicate."""
        self._require_guild(guild_id)
        keyword = keyword.strip()
        content = content.strip()
        cleaned_aliases = _clean_aliases(aliases, keyword)

        existing = await self.find_existing_lore(keyword, cleaned_aliases, guild_id)
        if existing:
            return existing

        return await self.knowledge_service.add_manual_entry(
            keyword=keyword,
            content=content,
            domain=KnowledgeDomain.GENERAL.value,
            category=LORE_CATEGORY,
            guild_id=guild_id,
            created_by=created_by,
            aliases=cleaned_aliases,
            scope=KnowledgeScope.GUILD.value,
            source_type=MANUAL_LORE_SOURCE,
            sources=[source_message] if source_message else [],
            confidence=1.0,
        )

    async def suggest_lore(
        self,
        keyword: str,
        content: str,
        guild_id: Optional[int],
        requested_by: Optional[int],
        aliases: Optional[list[str]] = None,
        origin_message: str = "",
    ) -> Optional[KnowledgeCandidate]:
        """Create a pending lore candidate unless approved lore already exists."""
        self._require_guild(guild_id)
        keyword = keyword.strip()
        content = content.strip()
        cleaned_aliases = _clean_aliases(aliases, keyword)

        if await self.find_existing_lore(keyword, cleaned_aliases, guild_id):
            return None

        existing_candidate = await self.find_pending_lore_candidate(
            keyword, cleaned_aliases, guild_id,
        )
        if existing_candidate:
            return existing_candidate

        candidate = KnowledgeCandidate(
            keyword=keyword,
            summary=content,
            guild_id=guild_id,
            requested_by=requested_by,
            proposed_domain=KnowledgeDomain.GENERAL.value,
            proposed_category=LORE_CATEGORY,
            aliases=cleaned_aliases,
            sources=[],
            origin_message=origin_message or f"{keyword} | {content}",
            confidence=0.6,
            status=CandidateStatus.PENDING.value,
            risk_level=KnowledgeRiskLevel.MEDIUM.value,
            risk_reasons=["guild_lore_needs_admin_review"],
            trusted_sources=[],
            privacy_flags=[],
            auto_action=KnowledgeAutoAction.PENDING.value,
            assessed_at=datetime.utcnow(),
        )
        return await self.candidates.insert(candidate)

    # ------------------------------------------------------------------
    # 自动扫描（核心升级）
    # ------------------------------------------------------------------

    async def scan_messages_for_lore_candidates(
        self,
        messages: list[LoreScanMessage],
        guild_id: Optional[int],
        requested_by: Optional[int],
        *,
        min_count: int = 3,
        min_users: int = 2,
        max_candidates: int = 10,
        llm_verify: bool = False,
    ) -> LoreScanResult:
        """从消息列表中提取重复出现的短语，创建 pending lore 候选。

        执行阶段
        --------
        Pass 1 — 频次 + 用户多样性统计
            对每条通过安全过滤的消息提取词条，同时记录每个词条被哪些
            不同用户使用（user_sets）。过滤条件：
                count >= min_count  AND  unique_users >= min_users

        Pass 2 — 定义提取
            对已确认的候选词，在全部消息中搜索
            "X 就是/是指/的意思是 Y" 句式，提取含义写入摘要。

        Pass 3（可选）— LLM 批量语义验证
            将 top 候选 + 示例发给 LLM，判断是否真的像本群 lore；
            LLM 找到含义时写入摘要，判断不是 lore 时下调 confidence。

        设计约束（不变）
            - 从不自动批准任何 lore，候选始终为 PENDING
            - 从不调用外部搜索
            - 跳过含隐私信息的消息
        """
        self._require_guild(guild_id)
        min_count = max(2, min_count)
        min_users = max(1, min_users)
        max_candidates = max(1, max_candidates)
        result = LoreScanResult(scanned_messages=len(messages))

        # --- Pass 1：频次统计 + 用户多样性统计 ---
        counts: Counter[str] = Counter()
        user_sets: dict[str, set[int]] = defaultdict(set)
        examples: dict[str, list[LoreScanMessage]] = defaultdict(list)

        for message in messages:
            if not _is_scan_message_safe(message.content):
                continue
            terms = _extract_lore_terms(message.content)
            if not terms:
                continue
            result.considered_messages += 1
            for term in set(terms):
                counts[term] += 1
                # None 的 author_id 用 0 代替，保证 set 操作有效
                user_sets[term].add(message.author_id if message.author_id is not None else 0)
                if len(examples[term]) < 3:
                    examples[term].append(message)

        # 过滤：频次 AND 用户多样性 AND specificity
        ranked_terms = [
            term
            for term, count in counts.most_common()
            if count >= min_count
            and len(user_sets[term]) >= min_users
            and _is_specific_lore_term(term)
        ]
        # 排序：频次高 > 用户多 > 词条长 > 字母序
        ranked_terms.sort(key=lambda t: (-counts[t], -len(user_sets[t]), -len(t), t))
        selected = _dedupe_scan_terms(ranked_terms)
        result.candidate_terms = len(selected)

        # --- Pass 2：定义提取 ---
        selected_set = set(selected)
        definitions: dict[str, str] = _find_definitions_in_messages(messages, selected_set)

        # --- 构建候选列表（内存，暂不写入 DB）---
        # 多取一些候选给 LLM 过滤（最多 max_candidates * 2），
        # 保证 LLM 淘汰部分词条后仍有足够的高质量候选入库。
        pre_llm_limit = max_candidates * 2 if llm_verify and self.llm_client else max_candidates
        candidates_to_create: list[KnowledgeCandidate] = []
        for term in selected:
            if len(candidates_to_create) >= pre_llm_limit:
                break
            if await self.find_existing_lore(term, [], guild_id):
                result.skipped_existing.append(term)
                continue
            if await self.find_pending_lore_candidate(term, [], guild_id):
                result.skipped_pending.append(term)
                continue

            user_count = len(user_sets[term])
            summary = _scan_candidate_summary(
                term,
                counts[term],
                user_count,
                examples[term],
                definitions.get(term),
            )
            # confidence = 基础值 + 频次贡献 + 用户多样性贡献
            confidence = min(0.85, 0.40 + counts[term] * 0.04 + user_count * 0.05)
            candidates_to_create.append(KnowledgeCandidate(
                keyword=term,
                summary=summary,
                guild_id=guild_id,
                requested_by=requested_by,
                proposed_domain=KnowledgeDomain.GENERAL.value,
                proposed_category=LORE_CATEGORY,
                aliases=[],
                sources=[
                    src
                    for src in (_message_source_from_scan(m, guild_id) for m in examples[term])
                    if src
                ],
                origin_message="\n".join(
                    _preview_message(m.content, 120) for m in examples[term]
                ),
                confidence=confidence,
                status=CandidateStatus.PENDING.value,
                risk_level=KnowledgeRiskLevel.MEDIUM.value,
                risk_reasons=[
                    "guild_lore_scan_candidate",
                    f"repeated_{counts[term]}_messages",
                    f"used_by_{user_count}_users",
                    "requires_admin_meaning_check",
                ],
                auto_action=KnowledgeAutoAction.PENDING.value,
                assessed_at=datetime.utcnow(),
            ))

        # --- Pass 3（可选）：LLM 批量预过滤 ---
        # 在写入 DB 之前运行，LLM 明确拒绝的词条直接不入库。
        # confidence ≤ 0.25 是 _llm_verify_candidates 在 is_lore=False 时设置的标记值。
        # _llm_verify_candidates 返回被 LLM 明确确认为 lore 的数量（解析失败时为 0）。
        if llm_verify and self.llm_client and candidates_to_create:
            verified_count = await self._llm_verify_candidates(candidates_to_create, examples)
            passed   = [c for c in candidates_to_create if c.confidence > 0.25]
            rejected = [c for c in candidates_to_create if c.confidence <= 0.25]
            result.llm_filtered = [c.keyword for c in rejected]
            result.llm_verified  = verified_count   # LLM 明确确认为 lore 的数量
            # 只保留 LLM 通过的，且不超过 max_candidates
            candidates_to_create = passed[:max_candidates]

        # --- 写入 DB ---
        for candidate in candidates_to_create[:max_candidates]:
            result.created_candidates.append(await self.candidates.insert(candidate))

        return result

    # ------------------------------------------------------------------
    # LLM 批量语义验证（内部方法）
    # ------------------------------------------------------------------

    async def _llm_verify_candidates(
        self,
        candidates: list[KnowledgeCandidate],
        examples: dict[str, list[LoreScanMessage]],
    ) -> int:
        """对扫描候选做一次批量 LLM 语义分类，更新 confidence 和 summary。

        设计原则
        --------
        - LLM 只做语义判断，不做最终决定，管理员仍需手动批准。
        - is_lore=false 且 confidence > 0.5 → confidence 下调到 0.2，
          方便管理员快速过滤低质量候选。
        - 找到含义 → 在 summary 开头插入 "[LLM 识别含义]" 段落。
        - 任何解析/网络失败 → 保留原始候选不变，打 warning 日志。

        Returns:
            LLM 判断为"可能是本群 lore"的候选数量。
        """
        if not candidates:
            return 0

        # 构建每个候选的展示文本
        candidates_lines = []
        for candidate in candidates:
            ex_msgs = examples.get(candidate.keyword, [])
            ex_text = " | ".join(_preview_message(m.content, 60) for m in ex_msgs[:2])
            candidates_lines.append(
                f"- 词条：{candidate.keyword}　示例：{ex_text or '(无示例)'}"
            )
        candidates_text = "\n".join(candidates_lines)

        prompt = (
            "你是一个 Discord 服务器社群分析助手。\n\n"
            "以下是从服务器聊天记录中高频出现、被多个不同用户使用的词条，以及它们的使用示例。\n\n"
            "任务：判断每个词条是否可能是这个服务器的专属梗、称呼、黑话或约定俗成的说法"
            "（与一般日常用语区分）。\n\n"
            "评判标准：\n"
            "- 是本群 lore：群内特有名词、内部称呼、约定说法、游戏/活动专属名词、群友绰号\n"
            "- 不是本群 lore：普通日常用语、通用网络用语、一般动词/形容词\n\n"
            "只返回 JSON 数组（不要有其他文字），格式：\n"
            '[{"term": "词条", "is_lore": true或false, "confidence": 0.0到1.0, '
            '"definition": "一句话解释或空字符串"}]\n\n'
            f"词条及示例：\n{candidates_text}"
        )

        try:
            response = await self.llm_client.chat(
                [{"role": "user", "content": prompt}],
                max_tokens=600,
                temperature=0.2,
                timeout=20.0,
            )
        except Exception as exc:
            logger.warning("LLM lore verification failed: %s", exc)
            return 0

        # 解析 JSON
        try:
            start = response.find("[")
            end = response.rfind("]") + 1
            if start < 0 or end <= start:
                raise ValueError("No JSON array in LLM response")
            items: list[dict] = json.loads(response[start:end])
        except Exception as exc:
            logger.warning("Failed to parse LLM verification response: %s", exc)
            return 0

        llm_map: dict[str, dict] = {
            item["term"]: item
            for item in items
            if isinstance(item, dict) and "term" in item
        }

        verified_count = 0
        for candidate in candidates:
            item = llm_map.get(candidate.keyword)
            if not item:
                continue

            is_lore = bool(item.get("is_lore", True))
            llm_conf = float(item.get("confidence", 0.5))
            definition = str(item.get("definition", "")).strip()

            if not is_lore and llm_conf > 0.5:
                # LLM 确信不是 lore → 下调 confidence
                candidate.confidence = min(candidate.confidence, 0.2)
                candidate.risk_reasons = list(candidate.risk_reasons or []) + [
                    "llm_flagged_not_lore"
                ]
            else:
                verified_count += 1
                # 小幅上调 confidence
                candidate.confidence = min(0.9, candidate.confidence + llm_conf * 0.1)

            if definition and len(definition) >= 4:
                candidate.summary = f"[LLM 识别含义] {definition}\n\n" + candidate.summary

            try:
                await self.candidates.update(candidate)
            except Exception as exc:
                logger.warning("Failed to update candidate after LLM verify: %s", exc)

        return verified_count

    # ------------------------------------------------------------------
    # 查询 / 工具方法
    # ------------------------------------------------------------------

    async def search_lore(
        self,
        query: str,
        guild_id: Optional[int],
        limit: int = 5,
    ) -> list[KnowledgeEntry]:
        """Search approved lore visible only in the current guild."""
        if guild_id is None:
            return []
        entries = await self.knowledge_service.search_entries(
            query,
            guild_id,
            domain=KnowledgeDomain.GENERAL.value,
            category=LORE_CATEGORY,
            limit=max(limit * 5, 25),
        )
        return [entry for entry in entries if _is_guild_lore(entry, guild_id)][:limit]

    async def delete_lore(self, keyword: str, guild_id: Optional[int]) -> bool:
        """Delete one guild lore entry by keyword."""
        if guild_id is None:
            return False
        deleted = await self.entries.delete_by_keyword(
            keyword,
            guild_id,
            domain=KnowledgeDomain.GENERAL.value,
        )
        return deleted > 0

    async def stats(self, guild_id: Optional[int]) -> dict[str, int]:
        """Return basic approved/pending lore counts for a guild."""
        if guild_id is None:
            return {"approved": 0, "pending": 0}
        approved = len(await self._guild_lore_entries(guild_id))
        pending = len(await self.list_lore_candidates(guild_id, limit=500))
        return {"approved": approved, "pending": pending}

    async def add_aliases(
        self,
        keyword: str,
        aliases: list[str],
        guild_id: Optional[int],
    ) -> Optional[KnowledgeEntry]:
        """Add aliases to an existing guild lore entry."""
        if guild_id is None:
            return None
        target = await self.find_lore(keyword, guild_id)
        if not target:
            return None

        cleaned_aliases = _clean_aliases(aliases, target.keyword)
        conflict = await self.find_existing_lore(
            "",
            cleaned_aliases,
            guild_id,
            exclude_entry_id=target.entry_id,
        )
        if conflict:
            return None

        existing = {alias.lower() for alias in target.aliases}
        for alias in cleaned_aliases:
            if alias.lower() not in existing:
                target.aliases.append(alias)
                existing.add(alias.lower())
        return await self.entries.upsert(target)

    async def clear_pending_lore_candidates(self, guild_id: int) -> int:
        """Delete all PENDING lore candidates for a guild (不删除已审核/已拒绝的)。

        用于 `!lore_clear_candidates` 命令，让管理员在重新扫描前清空过时候选队列。
        只删除 status=PENDING 的 lore 候选，不影响已批准或已拒绝的记录，
        也不影响其他域（如 game/knowledge）的候选。

        Returns:
            实际删除的候选数量。
        """
        return await self.candidates.delete_by_category(
            guild_id,
            domain=KnowledgeDomain.GENERAL.value,
            category=LORE_CATEGORY,
            status=CandidateStatus.PENDING.value,
        )

    async def list_lore_candidates(
        self,
        guild_id: Optional[int],
        *,
        status: Optional[str] = CandidateStatus.PENDING.value,
        limit: int = 10,
    ) -> list[KnowledgeCandidate]:
        return await self.candidates.list_by_category(
            guild_id,
            domain=KnowledgeDomain.GENERAL.value,
            category=LORE_CATEGORY,
            status=status,
            limit=limit,
        )

    async def find_lore(self, keyword: str, guild_id: Optional[int]) -> Optional[KnowledgeEntry]:
        """Find a guild lore entry by exact keyword or alias."""
        if guild_id is None:
            return None
        keyword_lower = keyword.strip().lower()
        for entry in await self._guild_lore_entries(guild_id):
            aliases = {alias.lower() for alias in entry.aliases}
            if entry.keyword.lower() == keyword_lower or keyword_lower in aliases:
                return entry
        return None

    async def find_existing_lore(
        self,
        keyword: str,
        aliases: list[str],
        guild_id: Optional[int],
        *,
        exclude_entry_id: str = "",
    ) -> Optional[KnowledgeEntry]:
        """Find an approved lore conflict by keyword or alias."""
        if guild_id is None:
            return None
        terms = {keyword.strip().lower()} if keyword.strip() else set()
        terms.update(alias.strip().lower() for alias in aliases if alias.strip())
        if not terms:
            return None

        for entry in await self._guild_lore_entries(guild_id):
            if exclude_entry_id and entry.entry_id == exclude_entry_id:
                continue
            entry_terms = {entry.keyword.lower(), *(alias.lower() for alias in entry.aliases)}
            if terms & entry_terms:
                return entry
        return None

    async def find_pending_lore_candidate(
        self,
        keyword: str,
        aliases: list[str],
        guild_id: Optional[int],
    ) -> Optional[KnowledgeCandidate]:
        terms = {keyword.strip().lower()} if keyword.strip() else set()
        terms.update(alias.strip().lower() for alias in aliases if alias.strip())
        if not terms:
            return None
        for candidate in await self.list_lore_candidates(guild_id, limit=100):
            candidate_terms = {
                candidate.keyword.lower(),
                *(alias.lower() for alias in candidate.aliases),
            }
            if terms & candidate_terms:
                return candidate
        return None

    async def _guild_lore_entries(self, guild_id: int) -> list[KnowledgeEntry]:
        entries = await self.entries.visible_entries(guild_id)
        return [entry for entry in entries if _is_guild_lore(entry, guild_id)]

    @staticmethod
    def _require_guild(guild_id: Optional[int]) -> None:
        if guild_id is None:
            raise ValueError("Lore is guild-scoped and requires a guild_id")


# ---------------------------------------------------------------------------
# 模块级辅助函数
# ---------------------------------------------------------------------------

def _is_guild_lore(entry: KnowledgeEntry, guild_id: int) -> bool:
    return (
        entry.domain == KnowledgeDomain.GENERAL.value
        and entry.category.lower() == LORE_CATEGORY
        and entry.scope == KnowledgeScope.GUILD.value
        and entry.guild_id == guild_id
    )


def _clean_aliases(aliases: Optional[list[str]], keyword: str) -> list[str]:
    keyword_lower = keyword.strip().lower()
    cleaned: list[str] = []
    seen: set[str] = set()
    for alias in aliases or []:
        value = alias.strip()
        lowered = value.lower()
        if not value or lowered == keyword_lower or lowered in seen:
            continue
        cleaned.append(value)
        seen.add(lowered)
    return cleaned


def _is_scan_message_safe(content: str) -> bool:
    """判断消息是否适合参与 lore 扫描（排除隐私内容和无意义消息）。"""
    text = content.strip()
    if len(text) < 4:
        return False
    lowered = text.lower()
    if any(marker.lower() in lowered for marker in _SCAN_PRIVACY_MARKERS):
        return False
    if re.search(r"\b1[3-9]\d{9}\b", text):
        return False
    if re.search(r"\b\d{5,}@qq\.com\b", lowered):
        return False
    if re.fullmatch(r"[\W_草哈笑]+", text):
        return False
    return True


def _extract_lore_terms(content: str) -> list[str]:
    """从单条消息中提取潜在 lore 词条。

    提取路径（按信号强度排序）：
    1. 英文 named token（含特殊字符/混合大小写）
    2. 强信号模式（显式标注 + 各种引号/括号）
    3. 菇菇专属互动词
    4. 中文 n-gram（2-4 字滑动窗口，覆盖无显式标注的自然 lore 词）

    路径 4 信噪比最低，完全依赖后续频次（min_count）+ 用户多样性（min_users）
    过滤噪音；_dedupe_scan_terms 最后会合并子串重叠（如 "猫猫" 被 "猫猫头" 覆盖）。
    """
    # 预处理：去掉 URL 和 Discord 特殊格式
    text = re.sub(r"https?://\S+", " ", content)
    text = re.sub(r"<a?:\w+:\d+>|<@!?\d+>|<#\d+>", " ", text)
    terms: list[str] = []

    # 英文 named token
    for token in re.findall(r"\b[a-zA-Z][a-zA-Z0-9_!+#.-]{2,24}\b", text):
        lowered = token.lower()
        if lowered not in _SCAN_STOP_TERMS and _looks_like_named_token(token):
            terms.append(token)

    # 强信号模式（v2 新增 【】 方括号 和 "" 弯引号）
    for pattern in _STRONG_LORE_PATTERNS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            term = _normalize_scan_term(match.group(1))
            if _is_specific_lore_term(term):
                terms.append(term)

    # 菇菇专属互动词
    for match in re.finditer(
        r"(吃|打|骂|夸|抱|亲|rua|看|找|叫|欺负|迫害)了?菇菇",
        text, flags=re.IGNORECASE,
    ):
        prefix = _normalize_scan_term(match.group(1))
        term = f"{prefix}菇菇"
        if _is_specific_lore_term(term):
            terms.append(term)

    # 中文 n-gram（路径 4）
    # 找出文本中所有连续汉字段，对每段做 3/2/4 字滑动窗口。
    # 优先 3 字（准确率高），再 2 字，再 4 字，依靠 _is_specific_lore_term
    # 和 _SCAN_STOP_TERMS 做一阶过滤，频次+多用户过滤做二阶去噪。
    #
    # 注意：下面两条额外规则只针对 n-gram 路径，不适用于路径 1-3
    # （路径 1-3 的词条已有显式信号，无需这类启发式过滤）：
    #   1. 以常见单字动词/介词开头的 2-3 字片段（如 "在玩"、"吃了" 等）通常是上下文碎片
    #   2. 3-4 字词条若前 2 字是 stop term（如 "觉得这"），也是碎片
    # 以下单字作为 2-3 字 n-gram 的开头字符时，几乎总是句子碎片：
    #   动词/介词前缀：在玩/去买/来了/到底/说说/看看/想到/喝了/玩了/找人/写了/做了/跑了/走了/买了/卖了/用了/听说
    #   "吃"：吃这个/吃了（吃菇菇 由 Path 3 专属捕获，不走 n-gram）
    #   "么"：在中文里 "么" 永远是后缀（什么/那么/怎么），不可能开头
    _NGRAM_VERB_PREFIXES = frozenset("在去来到说看想喝玩找写做跑走买卖用听吃么")
    # 以下单字作为 n-gram 的结尾字符时，几乎总是句子片段：
    #   代词结尾：菇你/告诉我/帮助他 → 在称呼/转述语境里出现
    #   指示词结尾：吃这/看那 → 总是跟着宾语，不是独立词条
    _NGRAM_FRAG_ENDINGS = frozenset("你我他她它们这那")
    for cjk_seg in re.findall(r"[一-鿿]{2,}", text):
        for n in (3, 2, 4):
            if len(cjk_seg) < n:
                continue
            for i in range(len(cjk_seg) - n + 1):
                sub = cjk_seg[i : i + n]
                normalized = _normalize_scan_term(sub)
                if len(normalized) < 2:
                    continue
                if not _is_specific_lore_term(normalized):
                    continue
                # n-gram 专属过滤 1：以高频单字动词/介词/后缀字开头的 2-3 字片段
                if len(normalized) in (2, 3) and normalized[0] in _NGRAM_VERB_PREFIXES:
                    continue
                # n-gram 专属过滤 2：3-4 字词条前 2 字是 stop term（上下文碎片）
                if 3 <= len(normalized) <= 4 and normalized[:2] in _SCAN_STOP_TERMS:
                    continue
                # n-gram 专属过滤 3：以代词/指示词结尾（几乎必然是对话片段）
                if normalized[-1] in _NGRAM_FRAG_ENDINGS:
                    continue
                terms.append(normalized)

    # 保序去重（大小写不敏感：英文 token 路径保留大写，强模式路径已归一化小写，
    # 两条路径对同一词条可能产生 "ABC-1" 和 "abc-1"，需合并）
    seen_lower: set[str] = set()
    deduped: list[str] = []
    for t in terms:
        lk = t.lower()
        if lk not in seen_lower:
            seen_lower.add(lk)
            deduped.append(t)
    return deduped


def _find_definitions_in_messages(
    messages: list[LoreScanMessage],
    terms: set[str],
) -> dict[str, str]:
    """在消息中为已知候选词寻找定义性描述。

    只扫描包含候选词的消息（快速 `in` 检查避免全量正则扫描），
    匹配 "X 就是/是指/的意思是 Y" 句式。

    同一词条找到多个定义时保留第一个（假设第一次解释最完整）。

    Args:
        messages: 全部扫描消息列表。
        terms:    已确认的候选词集合。

    Returns:
        {term: definition_text}，只包含成功提取到定义的词条。
    """
    definitions: dict[str, str] = {}
    if not terms:
        return definitions

    for message in messages:
        content = message.content
        # 快速跳过：消息里没有任何候选词
        # 用 content.lower() 保证大小写不敏感（terms 已全部经 _normalize_scan_term 归一化为小写）
        content_lower = content.lower()
        if not any(t in content_lower for t in terms):
            continue

        for match in _DEFINITION_RE.finditer(content):
            term_raw = match.group(1)
            definition = match.group(2).strip()
            term = _normalize_scan_term(term_raw)

            if (
                term in terms
                and term not in _SCAN_STOP_TERMS
                and len(definition) >= 4
                and term not in definitions
            ):
                definitions[term] = definition

    return definitions


def _normalize_scan_term(text: str) -> str:
    """规范化词条：去掉语气词，转小写，去首尾空白。"""
    return re.sub(r"[的了呢啊吧吗嘛呀喔哦哇噢]", "", text.lower()).strip()


def _is_specific_lore_term(term: str) -> bool:
    """判断词条是否具体到足以成为 lore 候选。"""
    if len(term) < 2 or len(term) > 12:
        return False
    if term.lower() in _SCAN_STOP_TERMS:
        return False
    if re.fullmatch(r"[草哈笑w]+", term.lower()):
        return False
    if len(set(term)) == 1:
        return False
    if _looks_like_chat_fragment(term):
        return False
    return True


def _looks_like_named_token(token: str) -> bool:
    """英文 token 是否像专有名词（而不是普通词）。"""
    if any(ch.isdigit() for ch in token):
        return True
    if any(ch in token for ch in ("_", "-", "!", "+", "#", ".")):
        return True
    return any(ch.isupper() for ch in token[1:])


def _looks_like_chat_fragment(term: str) -> bool:
    """词条是否像对话碎片。"""
    if term.endswith(("觉得", "感觉", "怎么样", "什么", "这个", "那个", "今天", "昨天", "明天")):
        return True
    if term.startswith(("你觉", "我觉", "今天", "昨天", "明天", "就这个", "这个")):
        return True
    return False


def _dedupe_scan_terms(terms: list[str]) -> list[str]:
    """去除子串包含关系重复的词条（保留更长/更具体的那个）。"""
    selected: list[str] = []
    for term in terms:
        if any(term in chosen or chosen in term for chosen in selected):
            continue
        selected.append(term)
    return selected


def _scan_candidate_summary(
    term: str,
    count: int,
    user_count: int,
    examples: list[LoreScanMessage],
    definition: Optional[str],
) -> str:
    """生成候选摘要，写入频次、用户多样性和检测到的含义（若有）。"""
    definition_line = ""
    if definition:
        definition_line = f"**检测到可能的含义**：{definition}\n\n"

    example_lines = "\n".join(
        f"- {_preview_message(m.content, 80)}" for m in examples[:3]
    )
    return (
        f"{definition_line}"
        f"`{term}` 在最近扫描中出现 **{count}** 次，"
        f"由 **{user_count}** 个不同用户使用，可能是本群梗、称呼或约定。\n"
        "管理员批准前请确认真实含义；建议用 "
        f"`!lore_approve <candidate_id> | {term} 在本群表示...` 写入正式解释。\n"
        f"上下文示例：\n{example_lines}"
    )


def _preview_message(content: str, limit: int) -> str:
    text = " ".join(content.strip().split())
    return text[:limit] + ("..." if len(text) > limit else "")


def _message_source_from_scan(message: LoreScanMessage, guild_id: Optional[int]) -> Optional[str]:
    if guild_id is None or message.channel_id is None or message.message_id is None:
        return None
    return f"discord://{guild_id}/{message.channel_id}/{message.message_id}"
