"""语料体积分布：字幕 vs 事实，谁占了语料的字节/块数？

判定依据：chunk_size=600 会把长条目切碎，所以「条目数」不是「召回机会」。
按字节数 + 估算块数统计，找出是谁挤掉了事实。
"""
import io
import json
import re
from collections import Counter

d = json.load(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8'))
if isinstance(d, dict):
    for k in ('docs', 'items', 'data', 'records'):
        if isinstance(d.get(k), list):
            d = d[k]
            break

SUB = re.compile(r'\*\*[^*\n]{1,12}\*\*[：:]')
CH = 600


def txt(x):
    return x.get('text') or x.get('content') or ''


def sec(x):
    t = txt(x)
    m = re.match(r'【([^】>]{2,40})', t)
    return m.group(1) if m else '(无标题)'


buckets = Counter()
chars = Counter()
for x in d:
    t = txt(x)
    n = max(1, -(-len(t) // CH))
    kind = '字幕' if len(SUB.findall(t)) >= 3 else '事实'
    buckets[kind] += n
    chars[kind] += len(t)

tot_c = sum(chars.values())
tot_b = sum(buckets.values())
print('总字符: %d   估算块数(%d字/块): %d\n' % (tot_c, CH, tot_b))
for k in ('字幕', '事实'):
    print('  %-4s 字符 %8d (%5.1f%%)   块数 %5d (%5.1f%%)'
          % (k, chars[k], 100 * chars[k] / tot_c, buckets[k], 100 * buckets[k] / tot_b))

print('\n--- 按资料分类（前 14，按字符）---')
by = Counter()
byb = Counter()
for x in d:
    by[sec(x)] += len(txt(x))
    byb[sec(x)] += max(1, -(-len(txt(x)) // CH))
for s, c in by.most_common(14):
    print('  %8d 字  %5d 块  %s' % (c, byb[s], s))

# 条目长度分布
ls = sorted((len(txt(x)) for x in d), reverse=True)
print('\n最长 5 条: %s' % ls[:5])
print('中位数: %d' % ls[len(ls) // 2])
print('超过 3000 字的条目数: %d' % sum(1 for v in ls if v > 3000))
