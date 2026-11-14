"""盘点 lore 语料里混入的「指令型条目」——它们被当事实注入，会与 post_history 抢话语权。"""
import io
import json
import re

d = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())
print("lore 条目总数:", len(d))

texts = [it.get('text', '') for it in d]
INST = ['常被问到', '参考反应', '对话场景示例', '要点', '不要', '应该', '怎么说', '口吻', '示例']
hits = {}
for i, t in enumerate(texts):
    for k in INST:
        if k in t:
            hits.setdefault(k, []).append(i)

for k, idxs in hits.items():
    print("  含「%s」: %d 条" % (k, len(idxs)))

inst_idx = sorted({i for idxs in hits.values() for i in idxs})
print("\n被判定为指令型（含任一关键词）:", len(inst_idx),
      "→ 占 %.0f%%" % (100.0 * len(inst_idx) / len(texts)))

print("\n── 指令型样本（前 5 条，各截 300 字）──")
for i in inst_idx[:5]:
    print("\n[%d] %s" % (i, texts[i][:300].replace("\n", " ")))

print("\n\n── 纯事实型样本（前 3 条）──")
pure = [i for i in range(len(texts)) if i not in set(inst_idx)]
for i in pure[:3]:
    print("\n[%d] %s" % (i, texts[i][:250].replace("\n", " ")))

print("\n\n── 条目标题分布（前 20）──")
titles = {}
for t in texts:
    m = re.match(r'^\s*【([^】]{1,40})】', t)
    if m:
        titles[m.group(1)] = titles.get(m.group(1), 0) + 1
for k, v in sorted(titles.items(), key=lambda x: -x[1])[:20]:
    print("   %-50s %d" % (k, v))
print("   无标题条目:", sum(1 for t in texts if not re.match(r'^\s*【', t)))
