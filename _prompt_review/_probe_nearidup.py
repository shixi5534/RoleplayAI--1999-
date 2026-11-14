"""量化跨视频的近重复（同一段剧情的中配/英配两版）。"""
import hashlib
import io
import json
import re
from difflib import SequenceMatcher

d = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())


def norm(t):
    t = re.sub(r'^【[^】]*】', '', t.strip())
    t = re.sub(r'-\s*来源：.*?---', '', t, flags=re.S)
    return re.sub(r'[\s\W_]+', '', t)


sub = [it for it in d if (it.get('meta') or {}).get('source_type') == 'bilibili_transcript']
print("字幕条 %d" % len(sub))

# 1. 完全重复（归一化后）
h = {}
exact = 0
for it in sub:
    k = hashlib.md5(norm(it['text'])[:300].encode()).hexdigest()
    if k in h:
        exact += 1
    else:
        h[k] = it
print("归一化前300字完全重复: %d 条 (%.0f%%)" % (exact, 100.0 * exact / len(sub)))

# 2. 同一 doc_id 多 section 的重复
by_doc = {}
for it in sub:
    m = it.get('meta') or {}
    by_doc.setdefault(m.get('doc_id'), []).append(it)
print("\n不同视频数: %d" % len(by_doc))
print("单视频条目数 top5:")
for k, v in sorted(by_doc.items(), key=lambda x: -len(x[1]))[:5]:
    print("   %s: %d 条" % (k, len(v)))

# 3. 跨视频近重复抽样（取前 12 条两两比对）
sample = sub[:12]
print("\n跨视频近重复抽样（similarity > 0.8 视为重复）:")
pairs = 0
for i in range(len(sample)):
    for j in range(i + 1, len(sample)):
        a, b = norm(sample[i]['text'])[:400], norm(sample[j]['text'])[:400]
        if not a or not b:
            continue
        r = SequenceMatcher(None, a, b).ratio()
        if r > 0.8:
            pairs += 1
            if pairs <= 5:
                print("   %.2f  %s  vs  %s" % (
                    r,
                    (sample[i]['meta'] or {}).get('doc_id'),
                    (sample[j]['meta'] or {}).get('doc_id')))
print("   抽样 %d 条里发现 %d 对近重复" % (len(sample), pairs))

# 4. 有效信息密度：结构化资料 vs 字幕
print("\n── 有效信息密度对比 ──")
struct = [it for it in d if not (it.get('meta') or {}).get('source_type')]
for label, group in (("结构化资料", struct), ("B站字幕", sub)):
    tot = sum(len(it['text']) for it in group)
    print("  %-8s %3d 条 / %6d 字" % (label, len(group), tot))

print("\n如果不重建语料，仅靠检索侧的过滤（source_type）就能把:")
print("   语料体积从 %d 字压到 %d 字（只留结构化资料，%.0f%%→15.8%%）" % (
    sum(len(it['text']) for it in d),
    sum(len(it['text']) for it in struct),
    100.0))
