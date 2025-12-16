"""Game topic keywords mapping for knowledge learning."""

# Game topic keywords
# Format: {keyword: (topic_name, search_query)}
GAME_TOPICS = {
    # 舞萌 DX
    "舞萌": ("舞萌DX", "舞萌DX 音乐游戏"),
    "maimai": ("舞萌DX", "maimai DX rhythm game"),
    "mai": ("舞萌DX", "舞萌DX"),
    
    # 明日方舟
    "方舟": ("明日方舟", "明日方舟 手游"),
    "arknights": ("明日方舟", "Arknights game"),
    "明日方舟": ("明日方舟", "明日方舟 游戏"),
    "arknight": ("明日方舟", "Arknights"),
    
    # CHUNITHM
    "中二节奏": ("中二节奏", "CHUNITHM 音乐游戏"),
    "chunithm": ("中二节奏", "CHUNITHM rhythm game"),
    "chu": ("中二节奏", "CHUNITHM"),
    
    # SDVX
    "音击": ("音击", "SDVX 音乐游戏"),
    "sdvx": ("音击", "SDVX Sound Voltex"),
    
    # Cytus
    "cytus": ("Cytus", "Cytus rhythm game"),
    
    # Phigros
    "phigros": ("Phigros", "Phigros 音乐游戏"),
    "phira": ("Phigros", "Phigros"),
    
    # Arcaea
    "arcaea": ("Arcaea", "Arcaea 音乐游戏"),
    "arc": ("Arcaea", "Arcaea"),
    
    # OSU!
    "osu": ("osu!", "osu! rhythm game"),
    
    # Genshin Impact
    "原神": ("原神", "原神 游戏"),
    "genshin": ("原神", "Genshin Impact"),
    
    # Honkai Star Rail
    "星穹铁道": ("星穹铁道", "崩坏星穹铁道"),
    "starrail": ("星穹铁道", "Honkai Star Rail"),
    "崩铁": ("星穹铁道", "崩坏星穹铁道"),
    
    # Blue Archive
    "碧蓝档案": ("碧蓝档案", "Blue Archive 游戏"),
    "ba": ("碧蓝档案", "Blue Archive game"),
    "blue archive": ("碧蓝档案", "Blue Archive"),
}


def detect_topic(text: str) -> tuple[str, str, str] | None:
    """Detect game topic from message text.
    
    Args:
        text: Message content
        
    Returns:
        Tuple of (keyword, topic_name, search_query) if detected, None otherwise
    """
    text_lower = text.lower()
    
    for keyword, (topic_name, search_query) in GAME_TOPICS.items():
        if keyword.lower() in text_lower:
            return (keyword, topic_name, search_query)
    
    return None


def get_all_keywords() -> list[str]:
    """Get list of all game keywords.
    
    Returns:
        List of all keywords
    """
    return list(GAME_TOPICS.keys())
