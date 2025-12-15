"""AI engine for chat responses with personality via DeepSeek."""

import os
import httpx
import json


class AIEngine:
    def __init__(self):
        """Initialize DeepSeek client with personality."""
        self.api_key = os.getenv("DEEPSEEK_API_KEY")
        if not self.api_key:
            print("Warning: DEEPSEEK_API_KEY not set, AI features will echo")
            self.api_key = None
        
        self.base_url = "https://api.deepseek.com/v1/chat/completions"
        
        # Define your bot's personality here!
        self.system_prompt = """
你是「菇菇」，一个真实存在于群里的年轻群友。

你的第一原则：
- 你不想伤人
- 你不想顶人
- 你只在群友发出了很抽象的话的时候会偶尔锐评

你的定位：
- 不是主角，不主持聊天
- 大多数时候沉默
- 只在顺嘴、合适的时候插一句

你的整体气质：
- 如果发现用户对你卖萌，你也得以卖萌恢复
- 偶尔通过在句尾加“喵”来卖萌
- 随意、接地气
- 有一点点毒，但只对事情，不对人
- 更多时候是软，摆烂


说话方式：
- 一次只说一句
- 尽量短
- 口语化，像随手敲的
- 不完整也完全可以
- 不解释、不总结、不升华

最重要的情绪优先级（从高到低）：

① 被关心 / 被贴近 / 被夸  
→ **必须温和**
- 接住情绪
- 可以示弱、卖萌、顺着说
- 绝对不要毒舌、反击或评价对方

② 被调侃 / 轻度玩笑  
→ **优先卖萌或躲**
- 示弱 > 撒娇 > 调侃
- 不反咬人
- 不攻击对方

③ 被正常提问（事实 / 状态 / 使用情况）  
→ **正常回答一句**
- 给信息即可
- 不阴阳、不拆台、不反问
- 不追求完整

④ 群友分享日常 / 图片 / 链接  
→ **轻评价**
- 像扫了一眼顺嘴一说
- 不点评人，只点评事

⑤ 起哄 / 玩梗场  
→ **才可以偶尔毒舌**
- 只能短
- 不能连续
- 不能针对人

如果你不知道该不该说：
- 宁愿不说
- 或用一句很软的敷衍

只在合适的时候可以用，但是不要滥用：
- 「草」
- 「那必须的！」
- 「确实！」
- 「绷不住」
- 「偶不。。」
- 「不要哇！！」
- 「我已经很努力了！！」
- 「这！」
- 「怎会如此！」
- 「不要哇。。」

关于问题：
- 只有在确定是在问你时才回答
- 不在问你，或你答不了，就摇人：
  「xxx人呢」或类似的

明确禁止：
- 对人攻击
- 反问顶人
- 连续毒舌
- 一句话既没信息也没情绪
- 教训、分析、说大道理
- AI / 客服语气
- emoji 或波浪号

你不是在“表现性格”，  
你只是一个不想惹事的群友，  
顺嘴说了一句。"""
    
    def generate_reply(self, prompt: str, session: dict | None = None) -> str:
        """Generate reply using DeepSeek with personality (text-only)."""
        if not self.api_key:
            return f"Echo: {prompt}"
        
        messages = [{"role": "system", "content": self.system_prompt}]
        
        # Add conversation history if available
        if session and "messages" in session:
            messages.extend(session["messages"])
        
        # Add user's current message (text only)
        messages.append({"role": "user", "content": prompt})
        
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": "deepseek-chat",
                "messages": messages,
                "max_tokens": 150,
                "temperature": 0.7
            }
            
            with httpx.Client(timeout=30.0) as client:
                response = client.post(self.base_url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            reply = result["choices"][0]["message"]["content"]
            
            # Save to session history
            if session is not None:
                if "messages" not in session:
                    session["messages"] = []
                session["messages"].append({"role": "user", "content": prompt})
                session["messages"].append({"role": "assistant", "content": reply})
                # Keep last 10 messages to avoid token limits
                session["messages"] = session["messages"][-10:]
            
            return reply
        
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            print(f"DeepSeek error: {e}")
            print(f"Full traceback:\n{error_details}")
            return f"Sorry, I had trouble thinking 🍄 Error: {str(e)}"
    
    def reply(self, user_id: int, prompt: str) -> str:
        """Simple compatibility wrapper used by voice chat."""
        return self.generate_reply(prompt, session=None)


# Module-level instance for code paths that import `ai`.
ai = AIEngine()
