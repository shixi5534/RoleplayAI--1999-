"""最后一测：纯净语料 + dense 原始余弦（不走 hybrid 归一化），可分性如何？

结论用途：决定「分数门限」到底能不能救，还是必须上 cross-encoder。
"""
import asyncio
import io
import json
import re
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_embedder  # noqa: E402
from roleplay.core.knowledge.vector_store import KnowledgeBase  # noqa: E402

CH = 600
VID = re.compile(r'《|全剧情|剧情解析|万字解析|一口气|入坑必看|4K|中配|英配|电影画幅|录播')

QS = [
    ("你是谁", True), ("你的代号飞蛾怎么来的", True),
    ("康斯坦丁对你来说是什么人", True), ("77号公路那天发生了什么", True),
    ("你的发条装置是什么", True), ("阿尔卡纳和你什么关系", True),
    ("跟我说说你自己吧", True), ("普帕是谁叫的", True),
    ("我今天什么都做不好", False), ("苹果手机怎么充电", False),
    ("帮我写个python快排", False), ("明天天气怎么样", False),
    ("在吗", False), ("晚安", False), ("你吃饭了吗", False),
    ("推荐一部电影", False),
]


def load(p):
    d = json.load(io.open(p, encoding='utf-8'))
    if isinstance(d, dict):
        for k in ('docs', 'items', 'data', 'records'):
            if isinstance(d.get(k), list):
                return d[k]
    return d if isinstance(d, list) else []


def txt(x):
    return x.get('text') or x.get('content') or ''


def sec(x):
    m = re.match(r'【([^】>]{2,60})', txt(x))
    return m.group(1).strip() if m else ''


def to_docs(entries):
    out = []
    for x in entries:
        t = txt(x).strip()
        for i in range(0, len(t), CH):
            p = t[i:i + CH]
            if len(p.strip()) >= 30:
                out.append((p, {"section": sec(x), "namespace": "lore_wu_ming_zhe"}))
    return out


async def main() -> None:
    s = get_settings()
    emb = build_embedder(s)
    lore = load('data/knowledge/lore_wu_ming_zhe.json')
    spoken = load('data/knowledge/lore_wu_ming_zhe_spoken.json')
    fact = [x for x in lore if not VID.search(sec(x))]

    for label, entries in (("A 全库", lore), ("B 纯净+口吻", fact + spoken)):
        docs = to_docs(entries)
        kb = KnowledgeBase(embedder=emb, persist_dir=None)
        await kb.aadd([d[0] for d in docs], [d[1] for d in docs],
                      namespace="lore_wu_ming_zhe")
        print("\n" + "=" * 74)
        print("### %s (%d 块)  dense 原始余弦" % (label, len(docs)))
        rel, irr = [], []
        for q, is_rel in QS:
            r = await kb.asearch(q, top_k=3, namespaces=["lore_wu_ming_zhe"],
                                 hybrid=False)
            top = r[0].score if r else 0.0
            (rel if is_rel else irr).append(top)
            print("  [%s] %-20s %.4f | %s" % (
                "相" if is_rel else "无", q, top,
                (r[0].metadata or {}).get("section", "")[:24] if r else "-"))
        print("  → 相关 %.4f~%.4f   无关 %.4f~%.4f"
              % (min(rel), max(rel), min(irr), max(irr)))
        # 阈值扫描
        print("  阈值扫描（相关命中/无关误召，共 %d/%d）:" % (len(rel), len(irr)))
        for th in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
            print("    %.2f → 命中 %d/%d  误召 %d/%d"
                  % (th, sum(1 for v in rel if v >= th), len(rel),
                     sum(1 for v in irr if v >= th), len(irr)))


asyncio.run(main())
