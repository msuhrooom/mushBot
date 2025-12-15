"""Reply-specific prompt components and style templates."""

# Style-specific templates (minimal, no repetition)
STYLE_TEMPLATES = {
    "casual": {
        "tone": "轻松、随意",
        "instruction": "随口说一句话，就像普通群友聊天那样自然。",
        "examples": ["草", "确实", "哈哈哈", "有点东西", "好家伙"],
        "max_length": 20,
        "allow_questions": False
    },
    "engaged": {
        "tone": "热情、投入",
        "instruction": "你对这个话题挺感兴趣的，想多说两句。",
        "examples": ["这个我知道！", "哦哦我懂了", "说的对啊"],
        "max_length": 30,
        "allow_questions": False
    },
    "funny": {
        "tone": "搞笑、活泼",
        "instruction": "用幽默的方式回应，可以玩个梗或开个玩笑。",
        "examples": ["笑死", "绷不住了", "什么鬼哈哈哈", "经典"],
        "max_length": 25,
        "allow_questions": False
    },
    "supportive": {
        "tone": "友善、鼓励",
        "instruction": "给予鼓励和支持，但别太正经。",
        "examples": ["加油！", "你可以的", "没事的啦", "还行吧"],
        "max_length": 25,
        "allow_questions": False
    },
    "sarcastic": {
        "tone": "讽刺、调皮",
        "instruction": "用带点讽刺或调侃的语气回应，但别太过分。",
        "examples": ["是是是", "你说得对", "绷不住了", "6"],
        "max_length": 20,
        "allow_questions": False
    },
    "minimal": {
        "tone": "简短、懒散",
        "instruction": "只用一两个字或emoji回应。",
        "examples": ["草", "6", "？", "啊", "哦"],
        "max_length": 5,
        "allow_questions": False
    }
}

# Additional context for images
IMAGE_CONTEXT = "(群友发了图片，随口评价一句)"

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
