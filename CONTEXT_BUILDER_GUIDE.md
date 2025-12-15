# Context Builder Guide 🧠

## What is the Context Builder?

The **Context Builder** is the foundation of mushBot's human-like conversation system. It's responsible for:

1. **Collecting** conversation context (messages, user info, bot state)
2. **Formatting** that context into structured prompts for the LLM
3. **Enriching** prompts with mood, memories, and expression hints

Think of it as the "assembler" that packages all the information the AI needs to respond naturally.

## Architecture

```
┌─────────────────────────────────────────────────┐
│           Context Builder                       │
├─────────────────────────────────────────────────┤
│                                                 │
│  Input:                                         │
│  ├─ Recent messages (last 5-10)                │
│  ├─ Bot state (mood, cooldown, focus)          │
│  ├─ User info (who's speaking)                 │
│  ├─ Memory snippets (optional)                 │
│  └─ Expression hints (optional)                │
│                                                 │
│  Output:                                        │
│  └─ Formatted prompt string for LLM            │
│                                                 │
└─────────────────────────────────────────────────┘
```

## Key Components

### 1. BotState
Tracks the bot's current state:
```python
BotState(
    mood="neutral",           # neutral, happy, tired, excited, annoyed
    bot_focus_count=0,        # How many recent messages mention the bot
    last_reply_time=0.0,      # When bot last replied
    cooldown_count=0,         # Cooldown counter
    recent_joke=False         # Did bot recently make a joke?
)
```

### 2. MessageContext
Represents a single message with metadata:
```python
MessageContext(
    author_name="Alice",
    author_id=123,
    content="今天天气真好",
    timestamp=datetime.now(),
    has_image=False,          # 📷 marker in prompt
    has_link=False,           # 🔗 marker in prompt
    is_reply_to_bot=False     # @菇菇 marker in prompt
)
```

### 3. ConversationContext
The complete context package:
```python
ConversationContext(
    recent_messages=[...],    # List of MessageContext
    bot_state=BotState(),     # Current bot state
    guild_name="Server",      # Where the conversation is
    channel_name="general",   
    memory_snippets=[...],    # Optional: relevant memories
    expression_hints=[...]    # Optional: learned expressions
)
```

## How It's Used

### In AI Chat Cog

The Context Builder is now integrated into `ai_chat.py`:

```python
# Build bot state from current state dictionary
bot_state = BotState(
    mood="neutral",
    bot_focus_count=state['bot_focus_count'],
    last_reply_time=state['last_reply_time'],
    cooldown_count=state['cooldown'],
    recent_joke=state['recent_joke']
)

# Build context from recent messages
conv_context = self.context_builder.build_from_message_data(
    message_data=recent[-10:],  # Last 10 messages
    bot_state=bot_state,
    bot_user_id=self.bot.user.id,
    guild_name=message.guild.name,
    channel_name=message.channel.name
)

# Format for prompt
prompt = conv_context.format_for_prompt(
    include_time=False,        # Hide timestamps for cleaner look
    include_context_header=True,  # Include mood/location
    max_messages=5             # Show last 5 messages
)
```

## Example Output

### Full Context (with header)
```
时间: 2024年12月15日 14:30
地点: 测试服务器 #闲聊
你的心情: happy 😊
(最近1条消息在讨论你)

最近的聊天:
Alice: 今天天气真好啊
Bob: 是啊，我们去公园吧
Alice: 好啊！
Charlie: @菇菇 你要来吗？ @菇菇
Alice: 看这个链接 https://example.com/cool-photo 🔗

相关记忆:
- Alice 喜欢户外活动
- 上次讨论过去海边

表达方式参考（不要生硬使用）:
- 当同意时：用'对头'而不是'是的'
- 当兴奋时：用'哇塞'
- 保持随意和口语化

（顺口插一句话，像普通群友随意评价，不超过25字，不问问题）
```

### Minimal Context (no header)
```
最近的聊天:
Alice: 好啊！
Charlie: @菇菇 你要来吗？ @菇菇
Alice: 看这个链接 https://example.com/cool-photo 🔗

（顺口插一句话，像普通群友随意评价，不超过25字，不问问题）
```

## Benefits Over Previous System

### Before (mushBot Old):
```python
# Simple string concatenation
context_lines = []
for msg in recent[-3:]:
    context_lines.append(f"{author}: {content}")
prompt = "\n".join(context_lines) + "\n\n(respond)"
```

**Problems:**
- ❌ No structured data
- ❌ No metadata (images, links, mentions)
- ❌ No bot state awareness
- ❌ No memory/expression integration
- ❌ Hard to extend

### Now (with Context Builder):
```python
# Structured, rich context
conv_context = builder.build_from_message_data(...)
prompt = conv_context.format_for_prompt(...)
```

**Benefits:**
- ✅ Structured data models
- ✅ Rich metadata (📷 🔗 @mentions)
- ✅ Bot state tracking (mood, cooldown)
- ✅ Memory & expression support
- ✅ Easy to extend with new features

## What's Maintained by Context Builder?

| Component | Maintained By | Used For |
|-----------|---------------|----------|
| **Recent messages** | ✅ Context Builder | Conversation history |
| **Bot mood** | ⏳ TODO: Mood Manager | Response tone |
| **Memory snippets** | ⏳ TODO: Memory System | Long-term context |
| **Expression hints** | ⏳ TODO: Expression Learner | Natural style |
| **User relationships** | ⏳ TODO: Person Info | Personalization |

✅ = Implemented
⏳ = Placeholder (will add later)

## Testing

Run the test script:
```bash
python test_context_builder.py
```

This will show you:
- How messages are formatted
- How bot state is included
- How memory/expressions are integrated
- Different formatting options

## Next Steps

The Context Builder is now the **foundation**. Future enhancements will plug into it:

1. **Mood Manager** → Will update `bot_state.mood` based on conversation
2. **Memory System** → Will populate `memory_snippets` with relevant facts
3. **Expression Learner** → Will populate `expression_hints` with learned patterns
4. **Brain Planner** → Will use context to decide WHEN to reply

All of these will work through the Context Builder, making it the central "assembly point" for conversation data.

## API Reference

### ContextBuilder

**Methods:**
- `build_from_discord_messages(messages, bot_state, bot_user_id, ...)` 
  - Build from Discord.py Message objects
  
- `build_from_message_data(message_data, bot_state, bot_user_id, ...)`
  - Build from raw message tuples (used by ai_chat)
  
- `add_memory_snippets(context, memories)`
  - Add memory snippets to existing context
  
- `add_expression_hints(context, hints)`
  - Add expression hints to existing context

### ConversationContext

**Methods:**
- `format_for_prompt(include_time, include_context_header, max_messages)`
  - Format context into prompt string for LLM
  - Returns: `str` ready to send to AI

**Properties:**
- `recent_messages`: List of MessageContext
- `bot_state`: BotState object
- `memory_snippets`: List of memory strings
- `expression_hints`: List of expression hint strings

---

**Status:** ✅ Context Builder Complete
**Next:** 🚀 Brain Planner (decision making)
