"""Follow-up service — schedules and delivers delayed "回访" messages.

这是什么
--------
让菇菇像真群友一样"惦记"事情：有人说"待会去超市"，过几小时菇菇 @ TA 问
"超市买了啥菇"；有人说"明天考试"，第二天中午问"今天考得咋样呀"。

本模块负责"延迟回访"的全流程：从一句话里检测值得回访的事（规则 + LLM）、
排程入库、到点取出、触发时按菇菇语气渲染，以及回报感知（本人已汇报就撤回访）。
cog（cogs/followup.py）负责派发循环与命令；检测钩子挂在 cogs/ai_chat.py 的消息管道上。

与 chronicle 的关系
-------------------
chronicle : 已经发生的事，用于回忆（"dyrox删了频道"）
followup  : 将来要主动开口的事，有触发时刻 due_at，到点 @ 人

为什么用"持久化 + 轮询"而不是内存定时器
--------------------------------------
回访可能在几小时甚至第二天才触发，进程一重启 asyncio.sleep 就全丢了。
所以回访写进库（MongoDB，无 mongo 时退化为内存），由 FollowupCog 的
tasks.loop 每隔几十秒查一次"到点且仍 pending"的条目并派发。这是耐久调度
的标准做法，和 AsyncTask / tasks.loop 完美契合。

存储
----
MongoDB collection: followups
没有 MongoDB 时退化为内存列表（重启清空）

状态机
------
    pending ──claim──> fired       （到点被派发循环领取并发送）
    pending ──cancel─> cancelled   （!followup_cancel 或本人已主动汇报）

claim 是原子操作（Mongo find_one_and_update 带 status 条件），保证两次循环
重叠时同一条回访不会被发两遍。
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable, Optional
from uuid import uuid4

if TYPE_CHECKING:
    from services.llm_client import LLMClient

logger = logging.getLogger("followup_service")

TERMINAL_TTL_DAYS = 7   # fired/cancelled 条目多久后由 Mongo TTL 自动清理

# 安静时段（本地时间）：不在 [23:00, 08:00) 之间 @ 人。
# 明确日期/钟点类排程会避开安静时段；"待会/等会/一会"这种相对短延迟
# 保持"过一会"语义，不强行推到第二天早上。
QUIET_START_HOUR = 23
QUIET_END_HOUR = 8
MIN_DELAY_SECONDS = 60       # 最小延迟，避免"立刻"回访显得突兀
MAX_DELAY_SECONDS = 4 * 86400  # 最大延迟 4 天，挡住离谱排程
JITTER_MIN_SECONDS = 60      # 所有回访都加一点随机偏移，避免卡准点
JITTER_MAX_SECONDS = 10 * 60


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class FollowupEntry:
    """一条待发的回访。"""

    entry_id: str
    guild_id: int
    channel_id: int            # 在哪个频道说的，就回哪个频道
    user_id: int               # 到点 @ 谁
    user_name: str             # display name，仅用于展示/日志
    follow_up_text: str        # 回访正文，例如"超市买了啥菇？有没有给菇菇带礼物～"
    due_at: datetime           # 触发时刻（naive UTC，与 chronicle 一致）
    kind: str = "generic"      # errand/exam/trip/appointment/generic，便于后续分类
    trigger_text: str = ""     # 触发这条回访的原话，便于 debug 和后续生成语气
    status: str = "pending"    # pending | fired | cancelled
    dedup_key: str = ""        # 防重复：同一用户同类事一天只排一条
    created_at: datetime = field(default_factory=datetime.utcnow)

    def to_doc(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "guild_id": str(self.guild_id),
            "channel_id": self.channel_id,
            "user_id": self.user_id,
            "user_name": self.user_name,
            "follow_up_text": self.follow_up_text,
            "due_at": self.due_at,
            "kind": self.kind,
            "trigger_text": self.trigger_text,
            "status": self.status,
            "dedup_key": self.dedup_key,
            "created_at": self.created_at,
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "FollowupEntry":
        return cls(
            entry_id=doc.get("entry_id") or str(doc.get("_id", uuid4().hex[:12])),
            guild_id=int(doc.get("guild_id", 0)),
            channel_id=int(doc.get("channel_id", 0)),
            user_id=int(doc.get("user_id", 0)),
            user_name=doc.get("user_name", ""),
            follow_up_text=doc.get("follow_up_text", ""),
            due_at=doc.get("due_at", datetime.utcnow()),
            kind=doc.get("kind", "generic"),
            trigger_text=doc.get("trigger_text", ""),
            status=doc.get("status", "pending"),
            dedup_key=doc.get("dedup_key", ""),
            created_at=doc.get("created_at", datetime.utcnow()),
        )


# ---------------------------------------------------------------------------
# 检测：从一句话里识别"将来值得回访的事"（Phase 1，纯规则）
# ---------------------------------------------------------------------------

@dataclass
class FollowupIntent:
    """检测命中后的结构化结果：该排一条什么样的回访。"""

    kind: str               # errand/exam/trip/appointment/...（LLM 模式下更细）
    delay_seconds: int      # 从现在起多久后回访
    follow_up_text: str     # 回访正文（不含 @，cog 负责拼 mention）
    dedup_token: str        # 去重用，形如 "exam:2026-06-10"（同人同类同天只排一条）
    immediate_ack: Optional[str] = None   # 现在就想当场说的一句（"考试加油菇！"），可空


@dataclass
class FollowupResult:
    """detect_and_schedule 的返回：排好的回访 + 需当场发送的鼓励语。"""

    entry: Optional["FollowupEntry"]      # 排程成功的回访（去重命中或未检出时为 None）
    immediate_ack: Optional[str] = None   # 需 cog 当场发到频道的鼓励语，可空

    @property
    def scheduled(self) -> bool:
        return self.entry is not None


# 必须出现的"将来"信号（预筛）：没有任一就根本不进 LLM/规则，省成本也降误报。
# Phase 2 里它从"判定器"降级为"成本门控"——命中后由 LLM 真正判断，所以可以放宽一些。
_FUTURE_CUES = (
    "待会", "等会", "等下", "等等", "一会儿", "一会", "晚点", "过会", "回头", "马上", "待一会",
    "今晚", "今天晚上", "今夜", "晚上", "明天", "明儿", "明日", "后天", "大后天",
    "中午", "下午", "早上", "上午", "准备", "打算", "要去", "想去", "得去",
    "约", "约了", "约好", "预约", "报名", "计划", "回头", "晚些", "现在"
)

# "已经发生/办完"信号：命中则认为是事后汇报而非将来计划，不排程
_COMPLETED_MARKERS = (
    "回来了", "回来啦", "到家了", "考完", "面完", "买好了", "买到了",
    "办完", "结束了", "下班了", "弄完", "搞定了",
)

# 相对短时（"待会/等会"）标记 —— 触发相对延迟而非固定钟点
_SOON_MARKERS = ("待会", "等会", "等下", "等等", "一会儿", "现在", "一会", "晚点", "过会", "回头", "马上", "待一会")

# 明确的"哪天"
_TOMORROW = ("明天", "明儿", "明日")
_TODAY = ("今天", "今晚", "今夜")


@dataclass(frozen=True)
class _Category:
    """一类可回访事件的规则配置。"""
    name: str
    keywords: tuple[str, ...]
    default_day: int        # 没说哪天时，默认排到第几天后（0=今天）
    day_hour: int           # 排到某天时的默认钟点（本地）
    soon_minutes: int       # "待会"类相对延迟（分钟）
    template: Callable[[str], str]


def _exam_template(text: str) -> str:
    if "面试" in text:
        return "今天面试怎么样呀菇？顺不顺利～"
    if "答辩" in text:
        return "今天答辩过了吗菇？有没有被问倒呀～"
    return "今天考得怎么样呀菇？题目难不难～"


def _appointment_template(text: str) -> str:
    if any(k in text for k in ("看牙", "拔牙", "牙")):
        return "今天看牙还顺利吗菇？牙还疼不疼呀～"
    if "体检" in text:
        return "今天体检还顺利吗菇？身体棒棒就好啦～"
    return "今天去看医生还顺利吗菇？没什么大事就好～"


def _errand_template(text: str) -> str:
    if "快递" in text:
        return "快递到啦菇？是啥好东西呀，给菇菇看看～"
    if "二手" in text:
        return "淘到什么好二手了吗菇？给菇菇看看～"
    for place in ("超市", "商场", "菜市场", "菜场", "食堂", "便利店"):
        if place in text:
            return f"{place}回来啦菇？买了点啥好吃的，有没有给菇菇带一个呀～"
    return "刚说要出门办的事，淘到啥好东西了吗菇？给菇菇说说～"


def _trip_template(text: str) -> str:
    if "出差" in text:
        return "出差回来了吗菇？累不累呀，有没有给菇菇带特产～"
    if any(k in text for k in ("旅游", "旅行", "出去玩")):
        return "出去玩得开不开心呀菇？有没有给菇菇带点特产呀～"
    if any(k in text for k in ("回老家", "回家")):
        return "到家了吗菇？路上累不累呀～"
    return "回来了吗菇？玩得开心吗，有没有给菇菇带点啥～"


# 顺序很重要：先匹配更具体的类别（exam/appointment/trip），errand 最宽放最后
_CATEGORIES: tuple[_Category, ...] = (
    _Category(
        name="exam",
        keywords=(
            "考试", "考研", "期末", "期中", "高考", "中考", "四级", "六级",
            "雅思", "托福", "面试", "笔试", "答辩", "路考", "科目一", "科目二",
            "科目三", "驾照",
        ),
        default_day=1, day_hour=14, soon_minutes=180, template=_exam_template,
    ),
    _Category(
        name="appointment",
        keywords=(
            "看病", "看医生", "医院", "看牙", "拔牙", "体检", "手术",
            "复查", "打针", "挂号",
        ),
        default_day=1, day_hour=14, soon_minutes=240, template=_appointment_template,
    ),
    _Category(
        name="trip",
        keywords=(
            "出差", "旅游", "旅行", "出去玩", "回老家", "坐飞机",
            "高铁", "赶飞机", "机场",
        ),
        default_day=1, day_hour=19, soon_minutes=240, template=_trip_template,
    ),
    _Category(
        name="errand",
        keywords=(
            "超市", "商场", "菜市场", "菜场", "食堂", "便利店", "快递",
            "买菜", "去买", "购物", "逛街", "出门", "去趟",
        ),
        default_day=0, day_hour=19, soon_minutes=150, template=_errand_template,
    ),
)


# LLM 模式用的"延迟菜单"：只让模型在这些档里选，代码再换算成具体时刻，避免它
# 自由吐时间戳乱套。("rel", 分钟) = 相对短延迟；("abs", 第几天, 钟点) = 排到某天某点。
_DELAY_BUCKETS: dict[str, tuple] = {
    "in_2h": ("rel", 120),
    "in_4h": ("rel", 240),
    "tonight": ("abs", 0, 20),
    "tomorrow_noon": ("abs", 1, 12),
    "tomorrow_afternoon": ("abs", 1, 14),
    "tomorrow_evening": ("abs", 1, 19),
    "in_2d": ("abs", 2, 14),
    "in_3d": ("abs", 3, 14),
    "next_week": ("abs", 7, 14),
}
_DEFAULT_BUCKET = "tomorrow_afternoon"


_CN_NUMBERS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
}


def _parse_explicit_time_local(
    text: str,
    now_local: datetime,
    day_offset: int,
) -> Optional[datetime]:
    """Parse explicit local clock time from text.

    Examples:
    - "明天9点考试" -> tomorrow 09:00
    - "下午三点面试" -> today/tomorrow 15:00 depending on day_offset
    - "20:30 去超市" -> target day 20:30
    """
    match = re.search(r"(?:(早上|上午|中午|下午|晚上|今晚|夜里|凌晨)\s*)?(\d{1,2})[:：](\d{2})", text)
    if match:
        period, hour_text, minute_text = match.groups()
        hour = int(hour_text)
        minute = int(minute_text)
        if hour > 23 or minute > 59:
            return None
        hour = _apply_period(hour, period)
        return _target_local(now_local, day_offset, hour, minute)

    match = re.search(
        r"(?:(早上|上午|中午|下午|晚上|今晚|夜里|凌晨)\s*)?"
        r"(\d{1,2}|十[一二]?|[一二两三四五六七八九十])点"
        r"(?:(半)|(\d{1,2}|[一二两三四五六七八九十])分?)?",
        text,
    )
    if not match:
        return None

    period, hour_text, half, minute_text = match.groups()
    hour = _parse_cn_number(hour_text)
    if hour is None or hour > 23:
        return None
    if half:
        minute = 30
    elif minute_text:
        minute = _parse_cn_number(minute_text)
        if minute is None or minute > 59:
            return None
    else:
        minute = 0
    hour = _apply_period(hour, period)
    return _target_local(now_local, day_offset, hour, minute)


def _parse_cn_number(value: str) -> Optional[int]:
    """阿拉伯数字或中文数字 → int（"9"/"九" → 9），认不出返回 None。"""
    if value.isdigit():
        return int(value)
    return _CN_NUMBERS.get(value)


def _apply_period(hour: int, period: Optional[str]) -> int:
    if period in {"下午", "晚上", "今晚", "夜里"} and 1 <= hour < 12:
        return hour + 12
    if period == "中午" and 1 <= hour < 11:
        return hour + 12
    if period == "凌晨" and hour == 12:
        return 0
    return hour


def _is_past_local(target: datetime, now_local: datetime, *, margin_minutes: int) -> bool:
    """target 是否已落在过去（带 margin 容差）。统一各处"过期就顺延"的判断。"""
    return target <= now_local + timedelta(minutes=margin_minutes)


def _target_local(now_local: datetime, day_offset: int, hour: int, minute: int) -> datetime:
    target = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=day_offset)
    if day_offset == 0 and _is_past_local(target, now_local, margin_minutes=5):
        target += timedelta(days=1)
    return target

# Phase 4 回报感知：判断一条消息是不是在"汇报之前提过的事已经办完"，是就撤掉对应回访。
# 通用"完成"信号（需再叠加话题关联才取消，避免误撤）：
_REPORT_MARKERS = (
    "回来了", "回来啦", "到家了", "到了", "好了", "完了", "搞定", "结束",
    "拿到", "出结果", "弄完", "办完",
)
# 各类别专属的"完成"动词（命中即可判定是该类别的回报，无需再叠话题词）：
_KIND_DONE: dict[str, tuple[str, ...]] = {
    "exam": ("考完", "考好", "考砸", "没考好", "面完", "面试完", "答辩完", "考过"),
    "interview": ("面完", "面试完", "面好", "面砸"),
    "errand": ("买好", "买到", "逛完", "取到", "拿到"),
    "trip": ("玩好", "玩完", "回来了", "到家"),
    "appointment": ("看完", "看好", "做完", "拔完", "查完"),
    "task": ("做完", "写完", "做好了", "弄好了", "搞定了", "加好了", "整完", "完成了"),
}

_LLM_SYSTEM = """你是群聊机器人「菇菇」的助手。判断一条群友消息里，**说话人自己**是不是提到了\
"将来要去做的一件正经事，做完之后菇菇主动关心一句会很自然"。

算 has_followup=true（说话人自己将来要做、有个能问起来的结果）：
- 出门办事 / 跑腿：去超市、收二手、取快递、去逛、去办事、去取东西…
- 生活安排：考试、面试、比赛、看病、出差、旅行、去某地玩、约人、报名活动…
- 自己动手做的事：写代码、做东西、搞功能、修bug、画画、做手工…

判 has_followup=false：
- 对别人说的（"你加油""祝你顺利"）
- 已经发生过的（"我考完了""刚回来"）
- 纯闲聊、感慨、没有具体将来安排（"好困""今天天气真好"）
- 随口的吃喝 / 琐碎日常，事后没什么正经可问的（"去吃个零食""去吃呆呆""喝口水""去睡了""刷会手机"）

宁可**正经一点**：拿不准、或只是随口提一句吃点啥喝点啥，就判 false。

immediate_ack 留空只表示"不必特地鼓励"，不代表 has_followup=false。

输出严格 JSON（不要多余文字、不要解释）：
{
  "has_followup": true 或 false,
  "kind": "exam|interview|errand|trip|appointment|task|event|other",
  "delay_bucket": "in_2h|in_4h|tonight|tomorrow_noon|tomorrow_afternoon|tomorrow_evening|in_2d|in_3d|next_week",
  "immediate_ack": "想当场说的一句鼓励（如『考试加油菇！』）；不必鼓励就留空字符串（不影响 has_followup）",
  "follow_up_text": "到时候菇菇要发的回访，要带好奇心问『收获/结果』，别干巴巴问『做完了吗』——取快递问『是啥好东西呀』、收二手问『淘到什么好货了菇』、去超市问『买了啥好吃的』、考试问『考得怎么样』；可爱口语，结尾常带『菇』或『～』"
}

delay_bucket 选择原则：挑"这件事大概结束之后、问起来最自然"的时间点。
例：待会去超市/收二手→in_2h；待会要给菇菇加个功能→in_2h；今晚的活动→tonight；\
明天上午考试→tomorrow_afternoon；出差几天→in_2d 或 in_3d；下周面试→next_week。

has_followup 为 false 时，其余字段给空值即可。"""


# ---------------------------------------------------------------------------
# 仓库
# ---------------------------------------------------------------------------

class FollowupRepository:
    """持久化回访条目，支持 MongoDB 和内存两种模式。"""

    def __init__(self, mongo_manager=None) -> None:
        self.mongo = mongo_manager
        self._memory: list[FollowupEntry] = []

    @property
    def _enabled(self) -> bool:
        return self.mongo is not None and getattr(self.mongo, "enabled", False)

    async def setup_indexes(self) -> None:
        if not self._enabled:
            return
        await self.mongo.db.followups.create_index("entry_id", unique=True)
        # 派发循环的主查询：status=pending 且 due_at<=now
        await self.mongo.db.followups.create_index([("status", 1), ("due_at", 1)])
        await self.mongo.db.followups.create_index([("guild_id", 1), ("status", 1)])
        # 终态条目到期自动清理（仅 fired/cancelled 会被设置 expire_at）
        await self.mongo.db.followups.create_index("expire_at", expireAfterSeconds=0)

    async def insert(self, entry: FollowupEntry) -> FollowupEntry:
        if self._enabled:
            await self.mongo.db.followups.insert_one(entry.to_doc())
        else:
            self._memory.append(entry)
        return entry

    async def list_due(
        self, now: datetime, *, limit: int = 20
    ) -> list[FollowupEntry]:
        """返回到点（due_at<=now）且仍 pending 的条目，按 due_at 升序。"""
        if self._enabled:
            docs = await (
                self.mongo.db.followups
                .find({"status": "pending", "due_at": {"$lte": now}})
                .sort("due_at", 1)
                .limit(limit)
                .to_list(length=limit)
            )
            return [FollowupEntry.from_doc(d) for d in docs]

        result = [
            e for e in self._memory
            if e.status == "pending" and e.due_at <= now
        ]
        result.sort(key=lambda e: e.due_at)
        return result[:limit]

    async def list_pending(
        self, guild_id: int, *, limit: int = 30
    ) -> list[FollowupEntry]:
        """返回某服务器所有仍 pending 的回访，按 due_at 升序（供 !followups）。"""
        if self._enabled:
            docs = await (
                self.mongo.db.followups
                .find({"guild_id": str(guild_id), "status": "pending"})
                .sort("due_at", 1)
                .limit(limit)
                .to_list(length=limit)
            )
            return [FollowupEntry.from_doc(d) for d in docs]

        result = [
            e for e in self._memory
            if e.guild_id == guild_id and e.status == "pending"
        ]
        result.sort(key=lambda e: e.due_at)
        return result[:limit]

    async def has_pending_dedup(self, guild_id: int, dedup_key: str) -> bool:
        """该 guild 下是否已有同 dedup_key 的待发回访（用于去重）。"""
        if not dedup_key:
            return False
        if self._enabled:
            count = await self.mongo.db.followups.count_documents(
                {"guild_id": str(guild_id), "dedup_key": dedup_key, "status": "pending"}
            )
            return count > 0
        return any(
            e.guild_id == guild_id and e.dedup_key == dedup_key and e.status == "pending"
            for e in self._memory
        )

    async def list_pending_for_user(
        self, guild_id: int, user_id: int, *, limit: int = 20
    ) -> list[FollowupEntry]:
        """某用户在某 guild 下所有仍 pending 的回访（供回报感知/取消用）。"""
        if self._enabled:
            docs = await (
                self.mongo.db.followups
                .find({"guild_id": str(guild_id), "user_id": user_id, "status": "pending"})
                .sort("due_at", 1)
                .limit(limit)
                .to_list(length=limit)
            )
            return [FollowupEntry.from_doc(d) for d in docs]
        return [
            e for e in self._memory
            if e.guild_id == guild_id and e.user_id == user_id and e.status == "pending"
        ][:limit]

    async def count_active_for_user_since(
        self, guild_id: int, user_id: int, since: datetime
    ) -> int:
        """某用户自 since 起新建的、仍有效（pending/fired）的回访数量（供每日上限）。"""
        if self._enabled:
            return await self.mongo.db.followups.count_documents({
                "guild_id": str(guild_id),
                "user_id": user_id,
                "status": {"$in": ["pending", "fired"]},
                "created_at": {"$gte": since},
            })
        return sum(
            1 for e in self._memory
            if e.guild_id == guild_id and e.user_id == user_id
            and e.status in ("pending", "fired") and e.created_at >= since
        )

    async def claim(self, entry_id: str) -> bool:
        """原子地把一条 pending 标记为 fired，领取成功返回 True。

        Mongo 用 find_one_and_update 带 status 条件，保证并发/循环重叠时
        同一条不会被两个派发动作同时领取。
        """
        terminal_expire = datetime.utcnow() + timedelta(days=TERMINAL_TTL_DAYS)
        if self._enabled:
            res = await self.mongo.db.followups.find_one_and_update(
                {"entry_id": entry_id, "status": "pending"},
                {"$set": {
                    "status": "fired",
                    "fired_at": datetime.utcnow(),
                    "expire_at": terminal_expire,
                }},
            )
            return res is not None

        for e in self._memory:
            if e.entry_id == entry_id and e.status == "pending":
                e.status = "fired"
                return True
        return False

    async def cancel(self, entry_id: str, *, guild_id: Optional[int] = None) -> bool:
        """把一条 pending 标记为 cancelled，成功返回 True。"""
        terminal_expire = datetime.utcnow() + timedelta(days=TERMINAL_TTL_DAYS)
        if self._enabled:
            query: dict[str, Any] = {"entry_id": entry_id, "status": "pending"}
            if guild_id is not None:
                query["guild_id"] = str(guild_id)
            res = await self.mongo.db.followups.find_one_and_update(
                query,
                {"$set": {"status": "cancelled", "expire_at": terminal_expire}},
            )
            return res is not None

        for e in self._memory:
            if (
                e.entry_id == entry_id
                and e.status == "pending"
                and (guild_id is None or e.guild_id == guild_id)
            ):
                e.status = "cancelled"
                return True
        return False

    async def cancel_all_pending(self, guild_id: int) -> int:
        """把某 guild 下所有 pending 回访标记为 cancelled，返回清掉的数量（测试用）。"""
        terminal_expire = datetime.utcnow() + timedelta(days=TERMINAL_TTL_DAYS)
        if self._enabled:
            res = await self.mongo.db.followups.update_many(
                {"guild_id": str(guild_id), "status": "pending"},
                {"$set": {"status": "cancelled", "expire_at": terminal_expire}},
            )
            return res.modified_count

        count = 0
        for e in self._memory:
            if e.guild_id == guild_id and e.status == "pending":
                e.status = "cancelled"
                count += 1
        return count


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------

class FollowupService:
    """回访服务：检测、排程、到点领取、触发渲染、回报感知。

      - detect_and_schedule：从一句话里检测意图（LLM 优先、规则兜底）并排程
      - claim_due / render_text：到点原子领取 + 触发时按菇菇语气渲染
      - note_report_back：本人已主动汇报就撤掉对应回访
      - 护栏：dedup 去重、每人每天上限、安静时段钳制
    """

    def __init__(
        self,
        repository: FollowupRepository,
        *,
        local_utc_offset: int = 8,
        llm_client: Optional["LLMClient"] = None,
        max_per_user_per_day: int = 3,
        voice_rendering: bool = True,
    ) -> None:
        self.repository = repository
        self.local_utc_offset = local_utc_offset   # 群本地时区，用于"明天下午"等语义换算
        self.llm_client = llm_client               # 有则走 LLM 检测，无/失败则降级到规则
        self.max_per_user_per_day = max_per_user_per_day  # 每人每天回访上限，<=0 表示不限
        self.voice_rendering = voice_rendering     # 触发时是否用 LLM 渲染菇菇腔

    async def schedule(
        self,
        *,
        guild_id: int,
        channel_id: int,
        user_id: int,
        user_name: str,
        follow_up_text: str,
        due_at: datetime,
        kind: str = "generic",
        trigger_text: str = "",
        dedup_key: str = "",
    ) -> FollowupEntry:
        """登记一条将来要发的回访。"""
        entry = FollowupEntry(
            entry_id=uuid4().hex[:12],
            guild_id=guild_id,
            channel_id=channel_id,
            user_id=user_id,
            user_name=user_name,
            follow_up_text=follow_up_text,
            due_at=due_at,
            kind=kind,
            trigger_text=trigger_text,
            dedup_key=dedup_key,
        )
        await self.repository.insert(entry)
        logger.info(
            "[followup] scheduled %s for %s @ %s (kind=%s)",
            entry.entry_id, user_name, due_at.isoformat(), kind,
        )
        return entry

    # ------------------------------------------------------------------
    # 检测 + 排程（Phase 1：纯规则，无 LLM）
    # ------------------------------------------------------------------

    async def detect_and_schedule(
        self,
        *,
        text: str,
        guild_id: int,
        channel_id: int,
        user_id: int,
        user_name: str,
        now: Optional[datetime] = None,
    ) -> FollowupResult:
        """从一条消息里检测意图，命中且未重复则排程。

        返回 FollowupResult：.entry 是排好的回访（去重/未检出时为 None），
        .immediate_ack 是需要 cog 当场发出的鼓励语（可空）。
        """
        now = now or datetime.utcnow()
        intent = await self._detect(text, now)
        if intent is None:
            return FollowupResult(entry=None)

        dedup_key = f"{user_id}:{intent.dedup_token}"
        if await self.repository.has_pending_dedup(guild_id, dedup_key):
            # 同人同类同天已排过 → 不重复排程，也不重复鼓励
            logger.debug("[followup] dedup hit for %s, skip", dedup_key)
            return FollowupResult(entry=None)

        # 每人每天上限：超了就不再排程，但当场鼓励语仍可发（便宜且不烦人）。
        # 窗口用真实墙钟（条目 created_at 也是 utcnow），与传入的 now 无关。
        if self.max_per_user_per_day > 0:
            since = datetime.utcnow() - timedelta(days=1)
            active = await self.repository.count_active_for_user_since(
                guild_id, user_id, since
            )
            if active >= self.max_per_user_per_day:
                logger.info("[followup] per-user cap reached for %s, skip schedule", user_id)
                return FollowupResult(entry=None, immediate_ack=intent.immediate_ack)

        due_at = now + timedelta(seconds=intent.delay_seconds)
        entry = await self.schedule(
            guild_id=guild_id,
            channel_id=channel_id,
            user_id=user_id,
            user_name=user_name,
            follow_up_text=intent.follow_up_text,
            due_at=due_at,
            kind=intent.kind,
            trigger_text=text[:200],
            dedup_key=dedup_key,
        )
        return FollowupResult(entry=entry, immediate_ack=intent.immediate_ack)

    async def _detect(
        self, text: str, now: datetime
    ) -> Optional[FollowupIntent]:
        """检测调度入口：LLM 优先，不可用或出错时降级到规则。

        预筛（_FUTURE_CUES）始终先跑，作为成本门控：连"将来"信号都没有的消息
        既不调 LLM 也不跑规则，直接放过。
        """
        text = (text or "").strip()
        if not text or not any(cue in text for cue in _FUTURE_CUES):
            return None

        if self.llm_client is not None and self.llm_client.is_available:
            try:
                return await self._llm_detect(text, now)
            except Exception as exc:
                logger.warning("[followup] LLM detect failed, fallback to rules: %s", exc)
                return self.detect_intent(text, now)

        # 没有 LLM → 纯规则
        return self.detect_intent(text, now)

    def detect_intent(
        self, text: str, now: Optional[datetime] = None
    ) -> Optional[FollowupIntent]:
        """纯规则检测：判断这句话是否值得回访，是则给出类别/延迟/回访语。

        判定顺序：
            1. 预筛：必须含"将来"信号（_FUTURE_CUES），否则直接 None
            2. 排除事后汇报（_COMPLETED_MARKERS）
            3. 精度护栏：是对别人说的（含"你"/@ 他人且无"我"）→ None
            4. 命中某个类别（exam/appointment/trip/errand）→ 算延迟 + 选模板
        """
        now = now or datetime.utcnow()
        text = (text or "").strip()
        if not text:
            return None

        # 1. 预筛：没有任何"将来"信号就不处理
        if not any(cue in text for cue in _FUTURE_CUES):
            return None

        # 2. 事后汇报不排程（"我考完试了"）
        if any(mark in text for mark in _COMPLETED_MARKERS):
            return None

        # 3. 精度护栏：明显是对别人说的（"你明天考试加油"）就别排给说话人
        has_first = any(m in text for m in ("我", "咱", "俺"))
        has_second = ("你" in text) or ("您" in text) or ("@" in text)
        if has_second and not has_first:
            return None

        # 4. 匹配类别
        category = next(
            (c for c in _CATEGORIES if any(kw in text for kw in c.keywords)),
            None,
        )
        if category is None:
            return None

        return self._build_intent(
            kind=category.name,
            follow_up_text=category.template(text),
            due_local=self._resolve_due_local(text, now, category),
            now=now,
        )

    def _resolve_due_local(
        self, text: str, now_utc: datetime, category: _Category
    ) -> datetime:
        """根据时间词把回访的本地触发时刻算出来（已做安静时段钳制）。

        设计取舍（Phase 1）：时段词（中午/下午/晚上）只参与预筛，不拿来定钟点——
        因为消息里的时段说的是"事件何时发生"，而我们要的是"事件之后再回访"，
        两者不是一回事。回访钟点一律用类别默认值（如考试默认次日 14:00），精确
        时机留给 Phase 2 的 LLM。这里只解决"排到哪天"和"待会=相对短延迟"。
        """
        now_local = now_utc + timedelta(hours=self.local_utc_offset)
        soon = any(m in text for m in _SOON_MARKERS)

        # 排到第几天后
        if "大后天" in text:
            day = 3
        elif "后天" in text:
            day = 2
        elif any(w in text for w in _TOMORROW):
            day = 1
        elif any(w in text for w in _TODAY) or soon:
            day = 0
        else:
            day = category.default_day

        # "待会/等会"必须是"过一会"，不因为安静时段被推成明早。
        if soon and day == 0:
            return now_local + timedelta(minutes=category.soon_minutes)

        explicit_event_time = _parse_explicit_time_local(text, now_local, day)
        if explicit_event_time is not None:
            return self._clamp_quiet(
                explicit_event_time + timedelta(minutes=category.soon_minutes)
            )

        target = now_local.replace(
            hour=category.day_hour, minute=0, second=0, microsecond=0
        ) + timedelta(days=day)

        # 当天的钟点已过（如默认排今天但现在已过点）→ 改为稍后回访
        if _is_past_local(target, now_local, margin_minutes=30):
            target = now_local + timedelta(minutes=category.soon_minutes)

        return self._clamp_quiet(target)

    @staticmethod
    def _clamp_quiet(local_dt: datetime) -> datetime:
        """把落在安静时段 [23:00, 08:00) 的时刻顺延到早上 8 点。"""
        if local_dt.hour >= QUIET_START_HOUR:
            nxt = (local_dt + timedelta(days=1)).replace(
                hour=QUIET_END_HOUR, minute=0, second=0, microsecond=0
            )
            return nxt
        if local_dt.hour < QUIET_END_HOUR:
            return local_dt.replace(
                hour=QUIET_END_HOUR, minute=0, second=0, microsecond=0
            )
        return local_dt

    # ------------------------------------------------------------------
    # LLM 检测路径（Phase 2）
    # ------------------------------------------------------------------

    async def _llm_detect(
        self, text: str, now: datetime
    ) -> Optional[FollowupIntent]:
        """用 LLM 判断意图。返回 FollowupIntent 或 None（None=LLM 判定没有）。

        失败（超时/解析错误等）会向上抛，由 _detect 捕获后降级到规则。
        """
        now_local = now + timedelta(hours=self.local_utc_offset)
        weekday = "一二三四五六日"[now_local.weekday()]
        user_prompt = (
            f"当前本地时间：{now_local:%Y-%m-%d %H:%M}（星期{weekday}）\n"
            f"群友消息：「{text}」\n\n"
            "请判断说话人自己是否有将来值得回访的事，按格式输出 JSON。"
        )
        data = await self.llm_client.json_chat(
            [
                {"role": "system", "content": _LLM_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            schema_name="followup",
            temperature=0.3,
            max_tokens=200,
            timeout=15.0,
        )

        if not data.get("has_followup"):
            return None

        follow_up_text = (data.get("follow_up_text") or "").strip()
        if not follow_up_text:
            # LLM 说有但没给回访语 → 退回规则模板；规则也认不出就放弃
            rule = self.detect_intent(text, now)
            if rule is None:
                return None
            follow_up_text = rule.follow_up_text

        kind = (data.get("kind") or "other").strip()[:20] or "other"
        bucket = (data.get("delay_bucket") or _DEFAULT_BUCKET).strip()
        immediate_ack = (data.get("immediate_ack") or "").strip() or None

        return self._build_intent(
            kind=kind,
            follow_up_text=follow_up_text,
            due_local=self._bucket_to_due_local(bucket, now_local),
            now=now,
            immediate_ack=immediate_ack,
        )

    def _bucket_to_due_local(self, bucket: str, now_local: datetime) -> datetime:
        """把 LLM 选的延迟档换算成本地触发时刻（已做安静时段钳制）。"""
        spec = _DELAY_BUCKETS.get(bucket) or _DELAY_BUCKETS[_DEFAULT_BUCKET]
        if spec[0] == "rel":
            return now_local + timedelta(minutes=spec[1])

        _, day, hour = spec
        due = now_local.replace(
            hour=hour, minute=0, second=0, microsecond=0
        ) + timedelta(days=day)
        if _is_past_local(due, now_local, margin_minutes=30):
            due = now_local + timedelta(hours=2)
        return self._clamp_quiet(due)

    @staticmethod
    def _apply_due_jitter(due_local: datetime) -> datetime:
        return due_local + timedelta(
            seconds=random.randint(JITTER_MIN_SECONDS, JITTER_MAX_SECONDS)
        )

    def _delay_seconds_from_due_local(self, due_local: datetime, now_utc: datetime) -> int:
        due_utc = due_local - timedelta(hours=self.local_utc_offset)
        delay = int((due_utc - now_utc).total_seconds())
        return max(MIN_DELAY_SECONDS, min(delay, MAX_DELAY_SECONDS))

    def _build_intent(
        self,
        *,
        kind: str,
        follow_up_text: str,
        due_local: datetime,
        now: datetime,
        immediate_ack: Optional[str] = None,
    ) -> FollowupIntent:
        """统一收尾：加随机偏移、算延迟、拼 dedup_token，产出 FollowupIntent。"""
        due_local = self._apply_due_jitter(due_local)
        return FollowupIntent(
            kind=kind,
            delay_seconds=self._delay_seconds_from_due_local(due_local, now),
            follow_up_text=follow_up_text,
            dedup_token=f"{kind}:{due_local:%Y-%m-%d}",
            immediate_ack=immediate_ack,
        )

    # ------------------------------------------------------------------
    # 触发时渲染菇菇腔（Phase 3）
    # ------------------------------------------------------------------

    async def render_text(
        self, entry: FollowupEntry, *, mood: Optional[str] = None
    ) -> str:
        """把存好的回访文案在触发时过一遍 LLM，贴合菇菇当下语气。

        无 LLM / 未开启 / 失败 → 原样返回存好的文案，绝不阻塞派发。
        """
        base = entry.follow_up_text
        if not self.voice_rendering or self.llm_client is None or not self.llm_client.is_available:
            return base
        try:
            mood_line = f"你现在的心情偏「{mood}」。" if mood else ""
            user_prompt = (
                f"群友之前提到：「{entry.trigger_text or base}」。\n"
                f"现在你要主动关心一下，想表达的意思是：「{base}」。\n"
                f"{mood_line}请用你自己的可爱口吻把这句话自然地说出来，"
                "只输出一句话，不要加引号，结尾可带『菇』或『～』。"
            )
            text = await self.llm_client.chat(
                [
                    {"role": "system", "content": "你是可爱、爱关心群友的群聊机器人菇菇。"},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.85,
                max_tokens=80,
                timeout=15.0,
            )
            text = text.strip().strip('"').strip("“”").strip()
            return text or base
        except Exception as exc:
            logger.warning("[followup] voice render failed, use base text: %s", exc)
            return base

    # ------------------------------------------------------------------
    # 回报感知：本人已主动汇报 → 撤掉待发回访（Phase 4）
    # ------------------------------------------------------------------

    async def note_report_back(
        self,
        *,
        text: str,
        guild_id: int,
        user_id: int,
    ) -> list[str]:
        """若消息像是在汇报"之前的事已办完"，撤掉对应的待发回访。

        返回被取消的 entry_id 列表。规则保守：要么命中类别专属完成动词，
        要么"通用完成信号 + 与原话共享一个类别关键词"，才会取消，避免误撤。
        """
        text = (text or "").strip()
        if not text:
            return []
        # 快速门：完全没有"完成"迹象就不查库
        has_kind_done = any(v in text for kws in _KIND_DONE.values() for v in kws)
        if not has_kind_done and not any(m in text for m in _REPORT_MARKERS):
            return []

        pendings = await self.repository.list_pending_for_user(guild_id, user_id)
        if not pendings:
            return []

        cancelled: list[str] = []
        for entry in pendings:
            if self._looks_like_report_for(text, entry):
                if await self.repository.cancel(entry.entry_id, guild_id=guild_id):
                    cancelled.append(entry.entry_id)
        if cancelled:
            logger.info(
                "[followup] report-back by %s cancelled %d pending: %s",
                user_id, len(cancelled), cancelled,
            )
        return cancelled

    @staticmethod
    def _looks_like_report_for(text: str, entry: FollowupEntry) -> bool:
        """判断 text 是不是在汇报 entry 这条回访对应的事。"""
        # (a) 类别专属完成动词（"考完""买好"）直接判定
        for verb in _KIND_DONE.get(entry.kind, ()):
            if verb in text:
                return True
        # (b) 通用完成信号 + 与原话共享一个类别关键词
        if any(m in text for m in _REPORT_MARKERS):
            category = next((c for c in _CATEGORIES if c.name == entry.kind), None)
            if category:
                for kw in category.keywords:
                    if kw in text and kw in entry.trigger_text:
                        return True
        return False

    async def claim_due(
        self, now: Optional[datetime] = None, *, limit: int = 20
    ) -> list[FollowupEntry]:
        """取出所有到点的回访并原子领取（标记 fired），返回归本次派发处理的条目。

        只有 claim 成功的条目才会返回，因此调用方拿到就可以安全发送，不会重发。
        """
        now = now or datetime.utcnow()
        due = await self.repository.list_due(now, limit=limit)
        claimed: list[FollowupEntry] = []
        for entry in due:
            if await self.repository.claim(entry.entry_id):
                entry.status = "fired"
                claimed.append(entry)
        return claimed

    async def list_pending(self, guild_id: int, *, limit: int = 30) -> list[FollowupEntry]:
        return await self.repository.list_pending(guild_id, limit=limit)

    async def cancel(self, entry_id: str, *, guild_id: Optional[int] = None) -> bool:
        return await self.repository.cancel(entry_id, guild_id=guild_id)

    async def clear_pending(self, guild_id: int) -> int:
        """清空某 guild 下所有待发回访，返回数量（测试用）。"""
        return await self.repository.cancel_all_pending(guild_id)
