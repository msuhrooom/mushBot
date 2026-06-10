"""离线对比 legacy vs brain：自造一批群聊场景，同一上下文同时喂两边，打印决策与话。

用法：python scripts/compare_legacy_brain.py
依赖 .env 里的 DEEPSEEK_API_KEY（和 bot 用同一把）。
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, "src")
from dotenv import load_dotenv
load_dotenv()

from types import SimpleNamespace

from services.llm_client import LLMClient
from services.ai_engine import AIEngine
from chat.context.context_builder import ConversationContext, MessageContext, BotState
from chat.brain.planner import BrainPlanner, ActionType
from chat.reply.reply_generator import ReplyGenerator
from chat.reaction.reaction_selector import ReactionSelector
from chat.mood.mood_manager import mood_manager, Mood
from chat.agent.brain import AgentBrain

GUILD = 999
BOT_ID = 1000

# 每个场景: (类型, [上下文消息...], 触发消息, 备注)。最后一条=触发。mention 表示被@。
SCENARIOS = [
    ("ambient", ["我一开始就没打算继续读数学", "计算机能做的东西多"], "其实我不知道前沿数学会不会死", "旁人深聊→应安静"),
    ("ambient", ["这周作业好多", "做不完了真的"], "前途一片光明啊！", "感叹→可复读"),
    ("ambient", ["又要早八", "起不来一点"], "不想上学！！！", "感叹→可复读"),
    ("ambient", ["有人给我一个脱壳机", "结果你猜怎么着"], "这脱壳机自己还加了壳！", "好玩→可顺势接梗"),
    ("ambient", ["foxtons中介避雷", "专坑留学生"], "学校旁边老破小全是它家的", "旁人吐槽中介→安静"),
    ("ambient", ["菇菇最近不太说话", "是不是高冷了"], "哎感觉菇菇还是有点太高冷了", "点名调侃→要接(别坐实高冷)"),
    ("ambient", ["晚上吃啥呢", "好纠结"], "我要吃蘑菇！", "调戏菇菇→示弱卖萌"),
    ("ambient", ["明天周末了", "终于"], "蘑菇明天我们吃些啥呀！", "直接问蘑菇→要接"),
    ("mention", ["这个gif好评", "哈哈哈"], "菇菇你觉得这个好笑吗", "被@提问→回"),
    ("ambient", ["饿了一上午", "中午吃啥"], "饿死了", "感叹→可复读"),
    ("ambient", ["你看这张图", "可爱吧"], "[图片]", "纯图→可react", True),
    ("ambient", ["我待会要去超市", "顺便买点菜"], "晚点去趟超市买菜", "将来计划→可排回访"),
    ("ambient", ["菇菇其实挺努力的", "别欺负它"], "菇菇好可爱", "被夸→温和卖萌"),
    ("ambient", ["这题答案是B", "对的没错"], "= =", "纯噪声→安静"),
    ("mention", ["llm读不懂手画扭结", "确实难"], "菇菇你说knot quandle能区分手性吗", "被@硬核问题→回/搜"),
    ("ambient", ["哈哈哈哈", "太离谱了"], "笑死了", "纯笑→可react或轻接"),
]


def build_context(ctx_msgs, trigger, has_image):
    msgs = []
    base = datetime.now() - timedelta(minutes=5)
    allm = [(f"群友{chr(65+i%3)}", c) for i, c in enumerate(ctx_msgs)] + [("某人", trigger)]
    for i, (author, content) in enumerate(allm):
        msgs.append(MessageContext(
            author_name=author, author_id=2000 + i, content=content,
            timestamp=base + timedelta(seconds=i * 30),
            has_image=(has_image and i == len(allm) - 1),
        ))
    return ConversationContext(
        recent_messages=msgs, bot_state=BotState(mood="neutral"),
        guild_name="测试群", channel_name="闲聊", bot_user_id=BOT_ID,
    )


async def run_legacy(planner, ai, replier, reactor, conv, content, is_mention, has_image):
    decision = await planner.decide_action(
        context=conv, is_mentioned=is_mention, fallback_enabled=True, search_allowed=False,
    )
    mood = mood_manager.get_mood_state(GUILD).current_mood
    if decision.action == ActionType.REPLY:
        if is_mention:
            prompt = (f"{conv.format_for_prompt(max_messages=8)}\n有人 @ 你说：{content}\n\n"
                      "（像普通群友一样直接回应，15字内，别装高冷。）")
        else:
            style = replier.select_style(conv, mood, has_image, len(content))
            prompt = replier.generate_prompt(conv, style, mood, has_image)
        txt = await ai.generate_reply(prompt, session=None)
        return f'reply  → "{txt.strip()}"'
    if decision.action == ActionType.REACT:
        r = reactor.select_reaction(content, 0.0, has_image, False, mood, "?" in content)
        return f"react  → {r.emoji}"
    if decision.action == ActionType.SEARCH:
        return "search → (会先搜再回)"
    return "stay_silent"


def fmt_brain(result):
    if result.status != "ok":
        return f"ERROR {result.error}"
    parts = []
    for e in result.effects:
        if e.type == "reply":
            parts.append(f'reply "{e.args.get("text","")}"')
        elif e.type == "react":
            parts.append(f'react {e.args.get("emoji","")}')
        elif e.type == "stay_silent":
            parts.append("stay_silent")
        else:
            parts.append(f"{e.type}{e.args}")
    return " + ".join(parts) if parts else "(空)"


async def main():
    llm = LLMClient(default_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))
    if not llm.is_available:
        print("DEEPSEEK_API_KEY 没读到，退出"); return
    planner = BrainPlanner(llm_client=llm)
    ai = AIEngine(llm_client=llm)
    replier = ReplyGenerator(bot_name="菇菇")
    reactor = ReactionSelector()
    brain = AgentBrain(llm, model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))

    print("=" * 78)
    for i, scen in enumerate(SCENARIOS, 1):
        typ, ctx_msgs, trigger, note = scen[0], scen[1], scen[2], scen[3]
        has_image = len(scen) > 4 and scen[4]
        is_mention = typ == "mention"
        conv = build_context(ctx_msgs, trigger, has_image)
        agent_input = SimpleNamespace(content=trigger, is_mentioned=is_mention, guild_id=GUILD, bot_user_id=BOT_ID)
        agent_context = SimpleNamespace(conversation=conv)

        legacy = await run_legacy(planner, ai, replier, reactor, conv, trigger, is_mention, has_image)
        brain_res = await brain.run_shadow(agent_input, agent_context)

        tag = "@菇菇" if is_mention else "ambient"
        print(f"\n#{i:02d} [{tag}] 「{trigger}」  — {note}")
        print(f"    LEGACY: {legacy}")
        print(f"    BRAIN : {fmt_brain(brain_res)}")
    print("\n" + "=" * 78)


if __name__ == "__main__":
    asyncio.run(main())
