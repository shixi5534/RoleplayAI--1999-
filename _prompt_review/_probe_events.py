"""沿 orchestrator._retrieve 的真实路径验证 events（长期记忆）是否真的被压制。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.knowledge.memory_tier import LongTermMemory  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    resolve_knowledge_namespaces, _filter_chunks, _score_group,
)
from roleplay.models.character import CharacterCard  # noqa: E402

Q = "维尔汀是谁"


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    card = CharacterCard.parse_raw_card(
        io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    )
    cid = "wu_ming_zhe"
    ns = resolve_knowledge_namespaces(card, cid)
    event_ns = f"events:{cid}"

    ltm = LongTermMemory(kb, decay_lambda=s.memory_decay_lambda,
                         retention_days=s.memory_retention_days)

    # 复刻 _retrieve 的真实分支
    other_ns = [n for n in ns if n != event_ns]
    print("ns        =", ns)
    print("event_ns  =", event_ns, "| in ns:", event_ns in ns)
    print("other_ns  =", other_ns, "\n")

    chunks = await kb.asearch(Q, top_k=s.top_k, namespaces=other_ns,
                              hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
    print("── 路线A：其余命名空间 asearch → %d 块" % len(chunks))
    for c in chunks:
        print("   [%.4f] ns=%-18s %s" % (
            c.score, (c.metadata or {}).get("namespace"), c.text[:50]))

    mem = await ltm.retrieve(Q, top_k=s.top_k, character_id=cid)
    print("\n── 路线B：长期记忆 _memory_tier.retrieve → %d 块" % len(mem))
    for c in mem:
        print("   [%.4f] ns=%-18s group=%-8s %s" % (
            c.score, (c.metadata or {}).get("namespace"),
            _score_group(c.metadata or {}), c.text[:50]))

    merged = chunks + mem
    print("\n── 合并后 %d 块，过 _filter_chunks ──" % len(merged))
    kept = _filter_chunks(merged)
    for c in kept:
        print("   [%.4f] group=%-8s %s" % (
            c.score, _score_group(c.metadata or {}), c.text[:50]))
    print("\n   合并后 events 存活:", any(
        str((c.metadata or {}).get("namespace", "")).startswith("events")
        for c in kept))

    # 字典序竞争：如果两者同处一个 group 会怎样
    print("\n── 若 events 与 lore 同组（对照组，证明必然被压制） ──")
    top = max(c.score for c in merged)
    print("   top1=%.4f → 相对门阈值 %.4f" % (top, top * 0.85))
    for c in merged:
        g = _score_group(c.metadata or {})
        print("   [%.4f] %-8s 过门=%s  %s" % (
            c.score, g, "是" if c.score >= top * 0.85 else "否", c.text[:40]))


asyncio.run(main())
