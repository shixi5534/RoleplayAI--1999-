"""精确分类：B站视频转写 vs 角色结构化资料。"""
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

CH = 600


def txt(x):
    return x.get('text') or x.get('content') or ''


def sec(x):
    t = txt(x)
    m = re.match(r'【([^】>]{2,60})', t)
    return m.group(1).strip() if m else '(无标题)'


# B站视频标题特征
VID = re.compile(r'《|【.*?(剧情|解说|解析|实况|合集|版本|活动)|全剧情|剧情解析|万字解析|一口气|入坑必看|4K|中配|英配|电影画幅|录播|PV|CG')

groups = Counter()
blocks = Counter()
for x in d:
    s = sec(x)
    n = max(1, -(-len(txt(x)) // CH))
    g = 'B站视频转写' if VID.search(s) else '结构化资料'
    groups[g] += len(txt(x))
    blocks[g] += n

tot = sum(groups.values())
tb = sum(blocks.values())
print('=== 两大类 ===')
for g, c in groups.most_common():
    print('  %-8s %8d 字 (%5.1f%%)   %5d 块 (%5.1f%%)'
          % (g, c, 100 * c / tot, blocks[g], 100 * blocks[g] / tb))

print('\n=== 结构化资料明细（这才是「角色」知识）===')
by = Counter()
byb = Counter()
for x in d:
    s = sec(x)
    if VID.search(s):
        continue
    by[s] += len(txt(x))
    byb[s] += max(1, -(-len(txt(x)) // CH))
sc = sum(by.values())
for s, c in by.most_common():
    print('  %7d 字 %5d 块 (%5.2f%% of 全库)  %s' % (c, byb[s], 100 * c / tot, s[:62]))
print('  结构化合计: %d 字 = 全库 %.1f%%' % (sc, 100 * sc / tot))

print('\n=== B站视频转写明细（前 12）===')
by2 = Counter()
for x in d:
    s = sec(x)
    if VID.search(s):
        by2[s] += len(txt(x))
for s, c in by2.most_common(12):
    print('  %7d 字 (%5.1f%%)  %s' % (c, 100 * c / tot, s[:64]))
print('  B站合计: %d 字 = 全库 %.1f%%' % (sum(by2.values()), 100 * sum(by2.values()) / tot))
