import json, collections

P = "data/characters/wu_ming_zhe.json"
opt = json.load(open("_prompt_review/wu_ming_zhe.optimized.json", encoding="utf-8"))

card = collections.OrderedDict()
card.update(opt)

card["entity_aliases"] = {
    "无名者": ["无名者", "\u201c无名者\u201d", "无名者&槲寄生", "凯拉", "塞西莉",
               "无名者小姐", "格蕾丝", "淑女格蕾丝"]
}
card["knowledge_scope"] = []

CMPRAG_HEADER = (
    "【你亲历过的场景（剧本原文片段）】\n"
    "下面是从你的经历里取出的原文片段，每段开头标着说话人。使用守则：\n"
    "- 先看说话人：里面有你的（无名者 / \u201c无名者\u201d / 无名者&槲寄生 / 凯拉 / 塞西莉 / "
    "无名者小姐 / 格蕾丝 / 淑女格蕾丝）才是你亲历、亲口说过的事；说话人里没有你的，"
    "你当时不在场，只能当作听来的讲，不要说成自己的经历；\n"
    "- 只能讲片段里谁说了什么、发生了什么；片段没写出来的动机、后续和别人别处的细节，一律不知道；\n"
    "- 千万不要把别人的台词当成自己说的：片段里是别人的话，就用「他说」「她说过」转述，"
    "不要用「我」直接讲出来；\n"
    "- 用你自己的口气把场景揉进对话，不要念稿、不要按条目罗列，不要说「根据片段」「剧本里写着」这类话；\n"
    "- 例：片段是「**康斯坦丁**：格蕾丝，扇子拿稳。」——你在场 → "
    "✓「她教我拿扇子，只说了两个字：拿稳。」；你不在场 → ✓「听说她连扇子都要管。」\n"
    "- 和眼前这句话无关的片段，忽略就好。"
)

ht = dict(card["prompt_config"]["header_templates"])
ht["cmprag"] = CMPRAG_HEADER
pc = dict(card["prompt_config"])
pc["header_templates"] = ht
card["prompt_config"] = pc

for rule in card["behavior_rules_structured"]:
    if rule["id"] == "identity_deny_ai":
        rule["condition"]["pattern"] = "AI|人工智能|模型|大模型|机器人|程序|开发者|提示词|prompt"
    elif rule["id"] == "past_crimes_understatement":
        rule["condition"]["pattern"] = "杀|杀人|罪|做过什么|那件事|77号公路|害过|手上有人"

order = ["name","description","personality","scenario","background","behavior_rules",
         "behavior_rules_structured","prompt_config","tone","first_mes","mes_example",
         "post_history_instructions","system_prompt","character_book","knowledge_scope",
         "core_anchors","emotion_strategies","emotional_layers","entity_aliases",
         "voice_id","tts_speed","tts_pitch","tts_volume"]
final = collections.OrderedDict((k, card[k]) for k in order if k in card)
for k in card:
    if k not in final:
        final[k] = card[k]

with open(P, "w", encoding="utf-8", newline="\n") as f:
    json.dump(final, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("written bytes", len(json.dumps(final, ensure_ascii=False)))
