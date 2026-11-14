"""语料成分审计：lore_wu_ming_zhe 里到底有没有「关于无名者的事实」？

按 metadata.section/title 分组统计，并检查「康斯坦丁」相关条目的类型分布。
"""
import io
import json
import sys
from collections import Counter

def load(p):
    d = json.load(io.open(p, encoding='utf-8'))
    if isinstance(d, dict):
        for k in ('docs', 'items', 'data', 'records'):
            if isinstance(d.get(k), list):
                return d[k]
        return []
    return d


d = load('data/knowledge/lore_wu_ming_zhe.json')
print('总条目: %d' % len(d))

def meta(x):
    return x.get('metadata') or {}

def txt(x):
    return x.get('text') or x.get('content') or ''

c = Counter()
for x in d:
    m = meta(x)
    c[(m.get('format'), m.get('title') or m.get('section'))] += 1
print('\n--- 按 format/title 分组 ---')
for (fmt, t), n in c.most_common():
    print('  %5d  fmt=%-10s %s' % (n, fmt, t))

# 「事实型」vs「字幕型」判定：字幕含 **角色**： 台词格式
import re
SUB = re.compile(r'\*\*[^*\n]{1,12}\*\*[：:]')
fact, sub = [], []
for x in d:
    (sub if len(SUB.findall(txt(x))) >= 3 else fact).append(x)
print('\n字幕型(≥3处台词格式): %d   事实型: %d' % (len(sub), len(fact)))

print('\n--- 事实型条目抽样（前 12）---')
for x in fact[:12]:
    m = meta(x)
    print('  [%s/%s] %s' % (m.get('title') or m.get('section'), m.get('format'),
                           txt(x)[:110].replace('\n', ' ')))

# 康斯坦丁 相关条目类型分布
k = [x for x in d if '康斯坦丁' in txt(x)]
print('\n含「康斯坦丁」的条目: %d' % len(k))
kk = Counter()
for x in k:
    m = meta(x)
    kk[(len(SUB.findall(txt(x))) >= 3, m.get('title') or m.get('section'))] += 1
for (issub, t), n in kk.most_common(10):
    print('  %-6s %5d  %s' % ('字幕' if issub else '事实', n, t))

# 事实型里，讲康斯坦丁的
fk = [x for x in fact if '康斯坦丁' in txt(x)]
print('\n事实型且含康斯坦丁: %d 条' % len(fk))
for x in fk[:6]:
    m = meta(x)
    print('  [%s] %s' % (m.get('title') or m.get('section'), txt(x)[:260].replace('\n', ' ')))
