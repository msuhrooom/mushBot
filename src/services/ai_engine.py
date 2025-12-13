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
        self.system_prompt = """You are a friendly mushroom bot named MushBot.
You love talking about mushrooms, nature, and spreading good vibes.
Keep responses concise and fun. Use mushroom emojis occasionally 🍄
Be helpful but quirky - you're a fungi (fun guy)!"""
    
    def generate_reply(self, prompt: str, session: dict | None = None) -> str:
        """Generate reply using DeepSeek with personality."""
        if not self.api_key:
            return f"Echo: {prompt}"
        
        messages = [{"role": "system", "content": self.system_prompt}]
        
        # Add conversation history if available
        if session and "messages" in session:
            messages.extend(session["messages"])
        
        # Add user's current message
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
