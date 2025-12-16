# Auto-Learner Improvements

## Issues Fixed

### 1. **Too Aggressive Learning from Casual Chat**
**Problem:** Auto-learner was triggering on casual expressions like "我要和你爆了" (casual emotional expressions).

**Solution:**
- Updated LLM prompt with better decision principles
- Added explicit rule: "如果消息是日常闲聊、抱怨、情绪表达（如"爆了"、"累了"、"疯了"），should_learn=false"
- Added rule: "只学习有具体含义的专有名词，不学习语气词、动词、形容词"
- Added example in prompt showing how to reject casual expressions

### 2. **Wrong Categorization (Slang vs Game Knowledge)**
**Problem:** Internet slang like "爆了" was being saved as game knowledge ("其他" category) instead of internet slang.

**Solution:**
- Added `is_slang` field to LLM decision output
- Added "网络黑话" as an explicit category option in prompt
- Implemented routing logic:
  - If `is_slang=true` or `category="网络黑话"` → save to `internet_slang` collection
  - Otherwise → save to `game_knowledge` collection
- Added note in prompt: "网络流行语、梗、俗语应该分类为"网络黑话"，并设置is_slang=true"

### 3. **Irrelevant Search Results**
**Problem:** When searching with game context (e.g., "舞萌 爆了"), got irrelevant results like YouTube help pages.

**Solution:**
- Added `_is_knowledge_irrelevant()` validation method that checks:
  - If the term doesn't appear in the knowledge summary
  - If summary contains indicators like "没直接说", "不知道", "YouTube帮助", "Google Help"
- Knowledge is skipped if it fails validation
- Prevents storing useless information in the database

## Technical Changes

### Modified Files
1. **`src/services/auto_learner.py`**
   - Updated `_llm_analyze_and_decide()` prompt with better rules and examples
   - Added `is_slang` field to decision schema
   - Updated `analyze_and_learn()` to route based on `is_slang`
   - Added `_is_knowledge_irrelevant()` validation method
   - Now properly routes to `add_slang_to_db()` for slang vs `add_game_knowledge()` for game terms

### Decision Flow
```
User Message → LLM Analysis → Decision
                                 ↓
                         is_slang == true?
                         ↙             ↘
                    Yes: Save to       No: Save to
                    internet_slang     game_knowledge
                    collection         collection
```

### Example Decision Output (Now)
```json
{
  "should_learn": false,
  "term": "",
  "category": "",
  "topic": "",
  "reason": "这是日常情绪表达/口语，'爆了'在这里是动词，不是专有名词，不需学习",
  "is_slang": false
}
```

## Testing Recommendations

1. **Test casual expressions should NOT trigger learning:**
   - "我要和你爆了"
   - "今天好累了"
   - "快疯了"

2. **Test slang SHOULD be categorized correctly:**
   - "yyds是什么意思" → should learn as slang
   - "鸟白系什么梗" → "鸟白系" might be slang if context is unclear

3. **Test game terms SHOULD still work:**
   - "迪拉熊好可爱" → should learn as 舞萌DX game knowledge
   - "白系终于鸟加了" → "白系" should learn as game knowledge if not slang

## Benefits

1. **Less noise:** Won't learn from every casual message
2. **Correct categorization:** Slang goes to slang DB, game terms to game DB
3. **Better quality:** Filters out irrelevant search results
4. **Clearer logs:** Shows `is_slang` flag in logs for debugging
