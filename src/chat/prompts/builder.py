"""PromptBuilder - Constructs modular, focused prompts for planner and reply generation."""

from typing import Optional
from chat.context.context_builder import ConversationContext
from . import base_prompts
from . import planner_prompts
from . import reply_prompts


class PromptBuilder:
    """Builds modular prompts from reusable components.
    
    This class centralizes prompt construction and reduces duplication.
    """
    
    def __init__(self, bot_name: str = "菇菇"):
        """Initialize the prompt builder.
        
        Args:
            bot_name: Name of the bot
        """
        self.bot_name = bot_name
    
    def build_planner_system_prompt(
        self,
        include_rules: bool = True,
        include_personality: bool = True
    ) -> str:
        """Build the Brain Planner system prompt.
        
        Args:
            include_rules: Include decision rules
            include_personality: Include personality reminder
            
        Returns:
            Formatted system prompt for planner
        """
        return planner_prompts.format_planner_system_prompt(
            bot_name=self.bot_name,
            include_rules=include_rules,
            include_personality=include_personality
        )
    
    def build_planner_user_prompt(self, context: ConversationContext) -> str:
        """Build the Brain Planner user prompt with context.
        
        Args:
            context: Conversation context
            
        Returns:
            Formatted user prompt with context
        """
        # Format context for planning
        context_str = context.format_for_prompt(
            include_time=True,
            include_context_header=True,
            max_messages=10
        )
        
        # Combine context with planning question
        return f"{context_str}\n\n{planner_prompts.PLANNER_USER_PROMPT}"
    
    def build_reply_prompt(
        self,
        context: ConversationContext,
        style: str,
        mood: str,
        has_image: bool = False
    ) -> str:
        """Build a reply generation prompt with style and mood.
        
        Args:
            context: Conversation context
            style: Reply style (e.g., 'casual', 'funny')
            mood: Bot mood (e.g., 'happy', 'tired')
            has_image: Whether current message has an image
            
        Returns:
            Complete reply generation prompt
        """
        # Build context section
        context_str = context.format_for_prompt(
            include_time=False,
            include_context_header=True,
            max_messages=5
        )
        
        # Build identity + constraints
        identity = base_prompts.format_bot_identity(self.bot_name)
        constraints = base_prompts.NATURAL_CONSTRAINTS
        
        # Build mood + style instruction
        mood_state = base_prompts.format_mood_state(mood)
        style_instruction = reply_prompts.format_style_instruction(
            style=style,
            mood_state=mood_state,
            has_image=has_image
        )
        
        # Assemble final prompt
        prompt = f"""{context_str}

{identity}

{style_instruction}

{constraints}"""
        
        return prompt
    
    def get_style_max_length(self, style: str) -> int:
        """Get the max length constraint for a style.
        
        Args:
            style: Reply style name
            
        Returns:
            Max length in characters
        """
        template = reply_prompts.get_style_template(style)
        return template['max_length']
    
    def get_style_examples(self, style: str) -> list[str]:
        """Get example replies for a style.
        
        Args:
            style: Reply style name
            
        Returns:
            List of example replies
        """
        template = reply_prompts.get_style_template(style)
        return template['examples']
