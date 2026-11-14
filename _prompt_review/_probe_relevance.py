"""关键判定：354 条字幕里，有多少真的和「无名者」有关？
如果大部分是别的角色的剧情（曲娘/1.6朔日手记），那它们对扮演无名者就是纯噪声。
"""
import io
import json
from collections import Counter

d = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())
sub = [it for it in d if (it.get('meta') or {}).get('source_type') == 'bilibili_transcript']

SELF = ["无名者", "Ms. Stranger", "飞蛾", "格蕾丝", "Lady Grace", "凯拉", "普帕", "Pupa"]
n_self = sum(1 for it in sub if any(s in it['text'] for s in SELF))
print("字幕 354 条中，提到「无名者本人」或其化名的: %d 条 (%.0f%%)"
      % (n_self, 100.0 * n_self / len(sub)))
print("→ 完全没提本人的: %d 条 (%.0f%%)" % (
    len(sub) - n_self, 100.0 * (len(sub) - n_self) / len(sub)))

# 按视频归类：哪些视频讲了无名者
by_doc = {}
for it in sub:
    m = it.get('meta') or {}
    doc = m.get('doc_id')
    by_doc.setdefault(doc, []).append(it)
docs_with_self = {k: v for k, v in by_doc.items() if any(
    any(s in it['text'] for s in SELF) for it in v)}
print("\n共 %d 个视频，其中 %d 个提到无名者" % (len(by_doc), len(docs_with_self)))
print("\n提到无名者的视频:")
for k, v in docs_with_self.items():
    title = (v[0].get('meta') or {}).get('section', '')[:52]
    print("   %-16s %2d 条  %s" % (k, len(v), title))

print("\n没提无名者的视频（前 12 个，即纯噪声）:")
no_self = {k: v for k, v in by_doc.items() if k not in docs_with_self}
for k, v in list(no_self.items())[:12]:
    title = (v[0].get('meta') or {}).get('section', '')[:52]
    print("   %-16s %2d 条  %s" % (k, len(v), title))
print("   共 %d 个视频 / %d 条" % (len(no_self), sum(len(v) for v in no_self.values())))

# 版本分布
print("\n── 字幕涉及的版本 ──")
ver = Counter()
for it in sub:
    t = (it.get('meta') or {}).get('section', '')
    for v in ["1.6", "2.6", "3.4", "1.0", "2.0", "3.0", "朔日手记", "不老春", "疯癫与文明"]:
        if v in t:
            ver[v] += 1
for k, v in ver.most_common():
    print("   %-12s %d 条" % (k, v))
