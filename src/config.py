"""Configuration handling for the bot."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass
class Config:
    token: str
    prefix: str
    default_lang: str
    data_dir: str = "data"
    mongodb_uri: str = ""
    auto_candidate_learning: bool = False
    auto_approve_low_risk: bool = True
    knowledge_trusted_domains: tuple[str, ...] = (
        "zh.moegirl.org.cn",
        "wiki.biligame.com",
        "fandom.com",
        "wikipedia.org",
        "bilibili.com/read",
    )
    knowledge_min_auto_approve_confidence: float = 0.85
    deepseek_model: str = "deepseek-chat"
    search_provider: str = "default"
    admin_user_id: int = 0
    vision_api_key: str = ""
    vision_model: str = "gemini-2.5-flash"
    vision_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    active_memory_recall: bool = True
    memory_recall_limit: int = 3
    search_action_enabled: bool = False
    search_action_only_mentioned: bool = False
    search_action_cache_seconds: int = 60
    lore_passive_suggest_enabled: bool = False
    lore_min_repeat_count: int = 3
    lore_min_users: int = 2          # 至少有多少个不同用户使用过，才进入 lore 候选
    lore_repeat_window_messages: int = 200
    followup_enabled: bool = True    # 是否从聊天里检测"将来要回访的事"并排程
    followup_local_utc_offset: int = 8   # 群成员本地时区相对 UTC 的小时偏移（用于"明天下午"等语义）
    followup_max_pending_per_user: int = 5   # 每人最多同时有几条"待发"回访（防积压），<=0 不限
    followup_min_gap_minutes: int = 120      # 同一人两条回访的最小间隔（错开，避免连环 @）
    followup_voice_rendering: bool = True    # 触发时是否用 LLM 把回访语过一遍菇菇当下语气
    reply_cooldown_seconds: int = 45         # 同频道两次"插话"回复的最小间隔（@ 不受限），越大越少话
    brain_shadow_enabled: bool = True        # Phase 1：是否运行新 Brain 影子模式
    brain_shadow_comparison_path: str = ""   # 影子对比 markdown 路径；空则使用 data_dir
    brain_mode: str = "shadow"               # legacy | shadow | live：谁来控制发送（live=新 Brain 接管）
    # 自发心跳（Phase 0：空转只打日志）
    heartbeat_enabled: bool = True           # 是否开启自发心跳循环
    heartbeat_dry_run: bool = True           # True=只打日志不真发（Phase 0）
    heartbeat_interval_minutes: int = 20     # 每隔多久扫一遍
    heartbeat_lull_minutes: int = 60         # 安静超过这么久才算"冷场"候选
    heartbeat_active_within_hours: int = 12  # 最后人类消息须在这么久内（否则是鬼城，不救）
    heartbeat_self_quiet_hours: int = 2      # 菇菇这么久内说过话就不主动
    heartbeat_eval_cooldown_minutes: int = 60  # 同频道两次 LLM 决策的最小间隔（控成本）
    heartbeat_max_per_channel_per_day: int = 1  # 每频道每天最多主动开口几次
    # maimai DX 查分（落雪咖啡屋 LXNS 开发者 API）
    maimai_lxns_token: str = ""          # LXNS 开发者 API 密钥（Authorization 头）
    maimai_font_path: str = ""           # 自绘版 B50 图用的 CJK 字体路径；空则自动探测系统字体
    # 官方素材包目录（有则用贴图版渲染，还原官方观感；没有则回退自绘版）
    maimai_resource_dir: str = ""        # 指向解压出的 static 目录；空=data_dir/maimai/resource
    maimai_b50_theme: str = "prism_plus" # 素材包主题子目录名
    # ONGEKI b110 查分：自建渲染服务地址（GET /player/{uid}、/b110/{uid}.png）
    ongeki_b110_api: str = ""            # 如 http://127.0.0.1:8090 或 https://api.msuhrooom.com/ongeki-b110
    # Slash 命令：填了服务器 ID（逗号分隔）就只对这些服务器注册，秒生效；空=全局注册（最长 1 小时铺开）
    debug_guilds: tuple[int, ...] = ()


def load_config() -> Config:
    """Load environment variables into a Config object."""
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set in the environment or .env file")

    prefix = os.getenv("COMMAND_PREFIX", "!")
    default_lang = os.getenv("DEFAULT_LANG", "en")
    data_dir = os.getenv("DATA_DIR", "data")
    mongodb_uri = os.getenv("MONGODB_URI", "")
    auto_candidate_learning = os.getenv("AUTO_CANDIDATE_LEARNING", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    auto_approve_low_risk = os.getenv("AUTO_APPROVE_LOW_RISK", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    trusted_domains_raw = os.getenv(
        "KNOWLEDGE_TRUSTED_DOMAINS",
        "zh.moegirl.org.cn,wiki.biligame.com,fandom.com,wikipedia.org,bilibili.com/read",
    )
    knowledge_trusted_domains = tuple(
        domain.strip().lower()
        for domain in trusted_domains_raw.split(",")
        if domain.strip()
    )
    try:
        knowledge_min_auto_approve_confidence = float(
            os.getenv("KNOWLEDGE_MIN_AUTO_APPROVE_CONFIDENCE", "0.85")
        )
    except ValueError:
        knowledge_min_auto_approve_confidence = 0.85
    deepseek_model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    search_provider = os.getenv("KNOWLEDGE_SEARCH_PROVIDER", "default")
    try:
        admin_user_id = int(os.getenv("ADMIN_USER_ID", "0"))
    except ValueError:
        admin_user_id = 0
    vision_api_key = os.getenv("VISION_API_KEY", "")
    vision_model = os.getenv("VISION_MODEL", "gemini-2.5-flash")
    vision_base_url = os.getenv(
        "VISION_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    )
    active_memory_recall = os.getenv("ACTIVE_MEMORY_RECALL", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        memory_recall_limit = int(os.getenv("MEMORY_RECALL_LIMIT", "3"))
    except ValueError:
        memory_recall_limit = 3
    search_action_enabled = os.getenv("SEARCH_ACTION_ENABLED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    search_action_only_mentioned = os.getenv("SEARCH_ACTION_ONLY_MENTIONED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        search_action_cache_seconds = int(os.getenv("SEARCH_ACTION_CACHE_SECONDS", "60"))
    except ValueError:
        search_action_cache_seconds = 60
    lore_passive_suggest_enabled = os.getenv("LORE_PASSIVE_SUGGEST_ENABLED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        lore_min_repeat_count = int(os.getenv("LORE_MIN_REPEAT_COUNT", "3"))
    except ValueError:
        lore_min_repeat_count = 3
    try:
        lore_min_users = int(os.getenv("LORE_MIN_USERS", "2"))
    except ValueError:
        lore_min_users = 2
    try:
        lore_repeat_window_messages = int(os.getenv("LORE_REPEAT_WINDOW_MESSAGES", "200"))
    except ValueError:
        lore_repeat_window_messages = 200
    followup_enabled = os.getenv("FOLLOWUP_ENABLED", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        followup_local_utc_offset = int(os.getenv("FOLLOWUP_LOCAL_UTC_OFFSET", "8"))
    except ValueError:
        followup_local_utc_offset = 8
    try:
        followup_max_pending_per_user = int(os.getenv("FOLLOWUP_MAX_PENDING_PER_USER", "5"))
    except ValueError:
        followup_max_pending_per_user = 5
    try:
        followup_min_gap_minutes = int(os.getenv("FOLLOWUP_MIN_GAP_MINUTES", "120"))
    except ValueError:
        followup_min_gap_minutes = 120
    followup_voice_rendering = os.getenv("FOLLOWUP_VOICE_RENDERING", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        reply_cooldown_seconds = int(os.getenv("REPLY_COOLDOWN_SECONDS", "90"))
    except ValueError:
        reply_cooldown_seconds = 90
    brain_shadow_enabled = os.getenv("BRAIN_SHADOW_ENABLED", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    brain_shadow_comparison_path = os.getenv("BRAIN_SHADOW_COMPARISON_PATH", "").strip()
    brain_mode = os.getenv("BRAIN_MODE", "shadow").strip().lower()
    if brain_mode not in {"legacy", "shadow", "live"}:
        brain_mode = "shadow"

    def _flag(name: str, default: str = "true") -> bool:
        return os.getenv(name, default).lower() in {"1", "true", "yes", "on"}

    def _int(name: str, default: int) -> int:
        try:
            return int(os.getenv(name, str(default)))
        except ValueError:
            return default

    heartbeat_enabled = _flag("HEARTBEAT_ENABLED", "true")
    heartbeat_dry_run = _flag("HEARTBEAT_DRY_RUN", "true")
    heartbeat_interval_minutes = _int("HEARTBEAT_INTERVAL_MINUTES", 20)
    heartbeat_lull_minutes = _int("HEARTBEAT_LULL_MINUTES", 60)
    heartbeat_active_within_hours = _int("HEARTBEAT_ACTIVE_WITHIN_HOURS", 12)
    heartbeat_self_quiet_hours = _int("HEARTBEAT_SELF_QUIET_HOURS", 2)
    heartbeat_eval_cooldown_minutes = _int("HEARTBEAT_EVAL_COOLDOWN_MINUTES", 60)
    heartbeat_max_per_channel_per_day = _int("HEARTBEAT_MAX_PER_CHANNEL_PER_DAY", 1)

    maimai_lxns_token = os.getenv("MAIMAI_LXNS_TOKEN", "").strip()
    maimai_font_path = os.getenv("MAIMAI_FONT_PATH", "").strip()
    maimai_resource_dir = os.getenv("MAIMAI_RESOURCE_DIR", "").strip()
    maimai_b50_theme = os.getenv("MAIMAI_B50_THEME", "prism_plus").strip() or "prism_plus"
    ongeki_b110_api = os.getenv("ONGEKI_B110_API", "").strip().rstrip("/")
    debug_guilds = tuple(
        int(part.strip())
        for part in os.getenv("DEBUG_GUILDS", "").split(",")
        if part.strip().lstrip("-").isdigit()
    )

    return Config(
        token=token,
        prefix=prefix,
        default_lang=default_lang,
        data_dir=data_dir,
        mongodb_uri=mongodb_uri,
        auto_candidate_learning=auto_candidate_learning,
        auto_approve_low_risk=auto_approve_low_risk,
        knowledge_trusted_domains=knowledge_trusted_domains,
        knowledge_min_auto_approve_confidence=knowledge_min_auto_approve_confidence,
        deepseek_model=deepseek_model,
        search_provider=search_provider,
        admin_user_id=admin_user_id,
        vision_api_key=vision_api_key,
        vision_model=vision_model,
        vision_base_url=vision_base_url,
        active_memory_recall=active_memory_recall,
        memory_recall_limit=max(0, memory_recall_limit),
        search_action_enabled=search_action_enabled,
        search_action_only_mentioned=search_action_only_mentioned,
        search_action_cache_seconds=max(0, search_action_cache_seconds),
        lore_passive_suggest_enabled=lore_passive_suggest_enabled,
        lore_min_repeat_count=max(1, lore_min_repeat_count),
        lore_min_users=max(1, lore_min_users),
        lore_repeat_window_messages=max(1, lore_repeat_window_messages),
        followup_enabled=followup_enabled,
        followup_local_utc_offset=followup_local_utc_offset,
        followup_max_pending_per_user=max(0, followup_max_pending_per_user),
        followup_min_gap_minutes=max(0, followup_min_gap_minutes),
        followup_voice_rendering=followup_voice_rendering,
        reply_cooldown_seconds=max(0, reply_cooldown_seconds),
        brain_shadow_enabled=brain_shadow_enabled,
        brain_shadow_comparison_path=brain_shadow_comparison_path,
        brain_mode=brain_mode,
        heartbeat_enabled=heartbeat_enabled,
        heartbeat_dry_run=heartbeat_dry_run,
        heartbeat_interval_minutes=max(1, heartbeat_interval_minutes),
        heartbeat_lull_minutes=max(1, heartbeat_lull_minutes),
        heartbeat_active_within_hours=max(1, heartbeat_active_within_hours),
        heartbeat_self_quiet_hours=max(0, heartbeat_self_quiet_hours),
        heartbeat_eval_cooldown_minutes=max(0, heartbeat_eval_cooldown_minutes),
        heartbeat_max_per_channel_per_day=max(1, heartbeat_max_per_channel_per_day),
        maimai_lxns_token=maimai_lxns_token,
        maimai_font_path=maimai_font_path,
        maimai_resource_dir=maimai_resource_dir,
        maimai_b50_theme=maimai_b50_theme,
        ongeki_b110_api=ongeki_b110_api,
        debug_guilds=debug_guilds,
    )
