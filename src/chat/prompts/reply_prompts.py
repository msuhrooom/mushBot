"""Reply-specific prompt components and style templates."""

# Style-specific templates (minimal, no repetition)
STYLE_TEMPLATES = {
    "casual": {
        "tone": "轻松、随意",
        "instruction": "随口说一句，就像普通群友聊天那样自然。说点新东西，不是在转述别人说了什么。优先：正常回复 > 抖机灵 > 口头禅。",
        "examples": ["确实", "有道理", "还行吧", "可以啊", "这也太离谱了"],
        "max_length": 20,
        "allow_questions": False
    },
    "engaged": {
        "tone": "热情、投入",
        "instruction": "你对这个话题挺感兴趣的，想多说两句。说点新东西，不是在解释或转述已有信息。",
        "examples": ["这个真的有意思", "没想到啊", "确实是这样", "有道理啊"],
        "max_length": 30,
        "allow_questions": False
    },
    "funny": {
        "tone": "搞笑、活泼",
        "instruction": "用幽默的方式回应，可以玩个梗或开个玩笑。抖机灵要有意义，别光说感叹词。",
        "examples": ["笑死", "绷不住了", "什么鬼哈哈", "经典", "太真实了"],
        "max_length": 25,
        "allow_questions": False
    },
    "supportive": {
        "tone": "友善、鼓励",
        "instruction": "给予鼓励和支持，但别太正经。说点有用的话。",
        "examples": ["加油", "没事的", "还行吧", "下次肯定行"],
        "max_length": 25,
        "allow_questions": False
    },
    "sarcastic": {
        "tone": "轻微吐槽、调皮",
        "instruction": "可以轻轻吐槽一下，但不能攻击、拒绝、摆烂，也不要显得不耐烦。",
        "examples": ["行吧算你会说", "这也能行", "绷不住了", "6"],
        "max_length": 20,
        "allow_questions": False
    },
    "minimal": {
        "tone": "简短、懒散",
        "instruction": "只用一两个字或emoji回应。这个风格只在实在没什么可说、很难正常回复或抖机灵时才用。",
        "examples": ["草", "6", "哦", "行"],
        "max_length": 5,
        "allow_questions": False
    }
}

# Additional context for images
IMAGE_CONTEXT = "(群友发了图片，直接说感受或反应——不要重新描述图里的内容，那些信息已经在上下文里了)"

def get_style_template(style: str) -> dict:
    """Get template for a specific style.
    
    Args:
        style: Style name (e.g., 'casual', 'funny')
        
    Returns:
        Style template dict
    """
    return STYLE_TEMPLATES.get(style.lower(), STYLE_TEMPLATES["casual"])

def format_style_instruction(
    style: str,
    mood_state: str,
    has_image: bool = False
) -> str:
    """Format style-specific instruction.
    
    Args:
        style: Reply style name
        mood_state: Current mood state text
        has_image: Whether message has an image
        
    Returns:
        Formatted instruction string
    """
    template = get_style_template(style)
    
    parts = [
        f"当前状态: {mood_state}",
        f"回复风格: {template['tone']}",
        "",
        template['instruction'],
        "",
        "要求:",
        f"- 不超过{template['max_length']}字"
    ]
    
    if not template['allow_questions']:
        parts.append("- 不要问问题")
    
    parts.append(f"\n参考例子: {', '.join(template['examples'])}")
    
    if has_image:
        parts.append(f"\n{IMAGE_CONTEXT}")
    
    return "\n".join(parts)
