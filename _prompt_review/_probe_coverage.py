"""验证 P1 建议的前提：结构化资料是否已覆盖字幕里的信息。
若覆盖 → 可以安全切掉字幕；若不覆盖（如曲娘），切掉会丢能力。
"""
import io
import json

d = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())
struct = [it for it in d if not (it.get('meta') or {}).get('source_type')]
sub = [it for it in d if (it.get('meta') or {}).get('source_type') == 'bilibili_transcript']

# 只在字幕出现、结构化资料里没有的实体词
probe = ["曲娘", "李正", "朱南斯", "异乡人关怀", "朔日手记", "黄沙道", "除夜宴",
         "葛生", "廊下夜话", "不老春", "仙人抚我顶", "黎晓莹"]

print("%-12s %-8s %-8s %s" % ("词", "结构化", "字幕", "判断"))
print("-" * 55)
only_sub = []
for w in probe:
    s_in = sum(1 for it in struct if w in it['text'])
    b_in = sum(1 for it in sub if w in it['text'])
    verdict = ""
    if b_in > 0 and s_in == 0:
        verdict = "⚠ 仅字幕有 → 切掉会丢"
        only_sub.append(w)
    elif s_in > 0:
        verdict = "✓ 已覆盖"
    print("%-12s %-8d %-8d %s" % (w, s_in, b_in, verdict))

print("\n仅存在于字幕的概念数: %d / %d" % (len(only_sub), len(probe)))

# 结构化资料里出现了多少角色名（说明它本身是有覆盖的）
print("\n── 结构化资料的实体覆盖抽样 ──")
chars = ["维尔汀", "康斯坦丁", "十四行诗", "勿忘我", "凯拉", "飞蛾", "无名者",
         "重塑之手", "圣洛夫", "司辰", "暴雨", "神秘学家", "77号公路"]
hit = 0
for c in chars:
    s_in = sum(1 for it in struct if c in it['text'])
    mark = "✓" if s_in else "✗"
    if s_in:
        hit += 1
    print("   %s %-12s %d 条" % (mark, c, s_in))
print("   覆盖 %d/%d" % (hit, len(chars)))

# 字幕独有信息量估计：字幕里出现的、结构化里完全没有的 4 字以上中文专名
import re
from collections import Counter
struct_text = "".join(it['text'] for it in struct)
cand = Counter()
for it in sub:
    for m in re.findall(r'[\u4e00-\u9fa5]{2,4}(?=娘|先生|小姐|大人)', it['text']):
        cand[m] += 1
new_ents = [(k, v) for k, v in cand.most_common(60) if k not in struct_text]
print("\n字幕中出现、结构化资料完全没提的「X娘/X先生」类称呼: %d 个" % len(new_ents))
for k, v in new_ents[:12]:
    print("   %s (×%d)" % (k, v))
