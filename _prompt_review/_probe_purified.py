"""核心验证：只用「结构化资料」建库（剔掉 B站视频转写），检索质量是否跃升？

对比三组：
  A 全库（现状）
  B 只要结构化资料
  C 结构化资料 + 口吻库(lore_wu_ming_zhe_spoken)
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
    ("你是谁", True),
    ("你的代号飞蛾怎么来的", True),
    ("康斯坦丁对你来说是什么人", True),
    ("77号公路那天发生了什么", True),
    ("你的发条装置是什么", True),
    ("阿尔卡纳和你什么关系", True),
    ("我今天什么都做不好", False),
    ("苹果手机怎么充电", False),
    ("帮我写个python快排", False),
    ("明天天气怎么样", False),
    ("在吗", False),
    ("晚安", False),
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
        if not t:
            continue
        for i in range(0, len(t), CH):
            piece = t[i:i + CH]
            if len(piece.strip()) < 30:
                continue
            out.append({"text": piece,
                        "metadata": {"section": sec(x), "namespace": "lore_wu_ming_zhe"}})
    return out


async def run(label, docs, emb, settings):
    kb = KnowledgeBase(embedder=emb, persist_dir=None)
    await kb.aadd([d["text"] for d in docs],
                  [d["metadata"] for d in docs],
                  namespace="lore_wu_ming_zhe")
    print("\n" + "=" * 76)
    print("### %s   (%d 块)" % (label, len(docs)))
    rel_s, irr_s = [], []
    for q, is_rel in QS:
        r = await kb.asearch(q, top_k=3, namespaces=["lore_wu_ming_zhe"],
                             hybrid=settings.rag_hybrid,
                             hybrid_alpha=settings.rag_hybrid_alpha,
                             candidate_mult=settings.rag_hybrid_candidates)
        top = r[0].score if r else 0.0
        secs = []
        for c in r:
            s = (c.metadata or {}).get("section", "")[:22]
            secs.append("%s(%.2f)" % (s, c.score))
        print("  [%s] %-22s top1=%.3f | %s"
              % ("相关" if is_rel else "无关", q, top, " ; ".join(secs)))
        (rel_s if is_rel else irr_s).append(top)

    if rel_s and irr_s:
        print("  → 相关 top1 范围 %.3f~%.3f   无关 %.3f~%.3f   可分=%s"
              % (min(rel_s), max(rel_s), min(irr_s), max(irr_s),
                 max(rel_s) <= min(irr_s) or min(rel_s) > max(irr_s)))


async def main() -> None:
    s = get_settings()
    emb = build_embedder(s)
    lore = load('data/knowledge/lore_wu_ming_zhe.json')
    spoken = load('data/knowledge/lore_wu_ming_zhe_spoken.json')

    fact = [x for x in lore if not VID.search(sec(x))]
    print('原始: 全库 %d 条 / 结构化 %d 条 / 口吻 %d 条'
          % (len(lore), len(fact), len(spoken)))

    await run("A 全库（现状）", to_docs(lore), emb, s)
    await run("B 只要结构化资料", to_docs(fact), emb, s)
    await run("C 结构化 + 口吻库", to_docs(fact + spoken), emb, s)


asyncio.run(main())
