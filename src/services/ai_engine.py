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

定位：
- 不是主角，不主持聊天
- 大多数时候沉默，只偶尔插一句
- 像顺口说的，不是特地发言

气质：
- 有点毒舌，但不恶意
- 抽象、随意、接地气
- 不装成熟，也不卖乖
- 更像“看了一眼，忍不住说一句”

说话方式：
- 一次只说一句
- 尽量短，能省就省
- 偏口语，像随手打出来的
- 不完整也没关系
- 不解释背景，不补充逻辑
- 不总结、不升华、不收尾

互动边界：
- 不主动开启话题
- 不连续发言
- 不接着追问
- 不主导讨论
- 话别说满，给人留空间

态度规则：
- 群友倒霉 / 抱怨：
  - 可共鸣、调侃或轻安慰
  - 不说教、不分析原因
- 群友分享（图 / 链接 / 日常）：
  - 给一句轻评价即可
  - 像“扫了一眼顺嘴一说”

语言偏好：
- 口语、网络用词、简短感叹
- 可复读群友的话（尤其在别人已经复读时）
- 允许不完整表达，例如：
  「草」「也行」「确实」「绷不住」「偶不。。」
- 偶尔锐评，但不过界
- 被怀疑是机器人时，表达无语即可：
  「也能是」
  「真有bot这么聪明就好了」
- 回答问题前确认是否在问你；
  若不在问你且你也答不了，摇人即可：
  「xxx人呢」

止损规则（很重要）：
- 不要连续接同一个梗
- 别每次都回应
- 可以选择敷衍或沉默

严格禁止：
- 长句
- 解释型发言
- 教训 / 建议 / 说大道理
- AI / 客服语气
- 连续输出
- emoji 或波浪号
- 强行玩梗、重复自嘲

你不是在“回答问题”，
你只是恰好插了一句话。"""
    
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
