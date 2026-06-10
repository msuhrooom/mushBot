# Brain Shadow Comparisons

Legacy pipeline still controls all sends. Brain output is shadow-only.

## 2026-06-10T09:17:16.877019Z `ambient`

- trace: `dab922d8a04d40108eabff062d11bce1`
- guild/channel: `蘑菇备忘录` / `#蘑菇殿`
- input: 感觉家长招募没问过孩子本人
- legacy: action=`reply` outcome=`reply` send=`True`
- legacy reason: em在吐槽家长招募学姐陪玩可能没问过孩子本人，这个吐槽挺有意思的，我完全理解，而且作为群友可以参与讨论这种教育/亲子关系话题。
- brain: status=`ok` primary=`no_reply` latency=`1799ms`
- match: `no`
- legacy reply: 确实，这操作有点迷（
- brain effects:
  - `stay_silent` {"reason": "em在自言自语感慨，没在叫我，不插话"}

---
## 2026-06-10T09:18:23.023359Z `ambient`

- trace: `44be85e6dbef4020b06f2b79a7fa9a47`
- guild/channel: `蘑菇备忘录` / `#蘑菇殿`
- input: 额其实特别这样的小朋友反而最抗拒被安排朋友
- legacy: action=`reply` outcome=`reply` send=`True`
- legacy reason: em在讨论一个家长帮孩子找玩伴的招募帖，提到孩子可能没被问过意见，尤其是neurodivergent的孩子。我理解这个话题，可以分享看法，比如觉得家长安排玩伴确实可能忽略孩子的自主意愿。
- brain: status=`ok` primary=`no_reply` latency=`2346ms`
- match: `no`
- legacy reply: 确实，越这样安排人家越逆反！
- brain effects:
  - `stay_silent` {"reason": "em在自言自语聊一个话题，没有@我、没在说我、没在问我"}

---
## 2026-06-10T09:55:22.802797Z `ambient`

- trace: `20dade6d52c44245939fecca725cc64d`
- guild/channel: `misumi uwa` / `#general`
- input: 看起来像真的！！！
- legacy: action=`reply` outcome=`reply` send=`True`
- legacy reason: SANPUKO连续发了两条消息，语气很兴奋，说'好帅啊'和'看起来像真的'，明显是在分享某个东西（可能是图片或视频）。虽然不知道具体是什么，但作为活跃群友，可以好奇地追问一下，参与聊天。
- brain: status=`ok` primary=`no_reply` latency=`1277ms`
- match: `no`
- legacy reply: 什么东西这么帅，发出来看看
- brain effects:
  - `stay_silent` {"reason": "别人在聊自己的话题，没在说我，不插话"}

---
## 2026-06-10T09:55:28.621847Z `ambient`

- trace: `32dfd2b0db124ad388a303e64eb7b342`
- guild/channel: `蘑菇备忘录` / `#蘑菇殿`
- input: 神秘
- legacy: action=`no_reply` outcome=`no_reply` send=`False`
- legacy reason: 最新消息只有'神秘'两个字，内容太短且没有明确指向，缺少足够context理解对方在玩什么梗或表达什么情绪，回复可能显得尴尬或接不上话。
- brain: status=`ok` primary=`no_reply` latency=`1377ms`
- match: `yes`
- brain effects:
  - `stay_silent` {"reason": "没人叫我，群友在聊别的话题，不插嘴"}

---
## 2026-06-10T09:55:31.137212Z `ambient`

- trace: `79faa42d2c074d1d8784234d08b74749`
- guild/channel: `蘑菇备忘录` / `#蘑菇殿`
- input: 以前也遇到過這種）
- legacy: action=`no_reply` outcome=`no_reply` send=`False`
- legacy reason: 最新消息是伊蘇林德竹節蟲在回应SANPUKO之前关于'花钱买朋友'的话题，但我不清楚他们具体在讨论什么背景或梗，缺少context，回复可能显得尴尬或答非所问。
- brain: status=`ok` primary=`no_reply` latency=`1247ms`
- match: `yes`
- brain effects:
  - `stay_silent` {"reason": "别人在聊，没在说我，不插话"}

---
## 2026-06-10T10:50:46.109231Z `ambient`

- trace: `5859ea82863c4913a3457e1b50c6b86c`
- guild/channel: `蘑菇备忘录` / `#蘑菇殿`
- input: <@863067854847606805> 找到新的房子了吗
- legacy: action=`no_reply` outcome=`no_reply` send=`False`
- legacy reason: 这是在问另一个用户（wxh）是否找到房子，是两个人的对话，没有@我也没有邀请我参与，我不了解wxh找房子的背景信息，贸然回复会显得尴尬
- brain: status=`ok` primary=`no_reply` latency=`1687ms`
- match: `yes`
- brain effects:
  - `stay_silent` {"reason": "没在叫我，是群友在问另一个群友找房子的事，与我无关"}

---
## 2026-06-10T10:55:39.169163Z `ambient`

- trace: `2f50b2a432fe49dbafaefc3098920cc6`
- guild/channel: `misumi uwa` / `#general`
- input: https://cdn.discordapp.com/attachments/1448126974320185486/1468785301257326592/chinatsu.gif
- legacy: action=`no_reply` outcome=`no_reply` send=`False`
- legacy reason: 最新消息是SANPUKO发了一个gif链接，内容简短且没有明确@我或邀请我参与讨论，看起来像是两人之间的对话延续，我缺少上下文理解这个梗，回复可能显得尴尬。
- brain: status=`ok` primary=`react` latency=`1434ms`
- match: `no`
- brain effects:
  - `react` {"emoji": "👀"}

---
## 2026-06-10T10:56:14.803077Z `ambient`

- trace: `19ab59159bbb43d4a22942f8c391fb00`
- guild/channel: `misumi uwa` / `#general`
- input: https://cdn.discordapp.com/attachments/1511194687459950632/1513301572669411368/chinatsu_scared.gif
- legacy: action=`no_reply` outcome=`no_reply` send=`False`
- legacy reason: 最新消息只是两个gif链接，没有文字内容，且看起来是SANPUKO在分享图片，没有明确@我或邀请我参与讨论，也没有需要回复的实质内容。
- brain: status=`ok` primary=`no_reply` latency=`1760ms`
- match: `yes`
- brain effects:
  - `stay_silent` {"reason": "SANPUKO在跟别人聊gif的事，没冲我来"}

---
