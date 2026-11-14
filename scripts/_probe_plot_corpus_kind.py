# -*- coding: utf-8 -*-
"""P10 第 6 项 plot 语料侧 source_kind 权威字段只读盘点。"""
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
K = ROOT / "data" / "knowledge"
corpus = json.loads((K / "plot_corpus_wu_ming_zhe.json").read_text(encoding="utf-8"))

print("corpus top keys:", list(corpus.keys()) if isinstance(corpus, dict) else type(corpus))
chunks = corpus.get("chunks") if isinstance(corpus, dict) else None
if chunks is None:
    for k, v in corpus.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            chunks = v
            print(f"  (using corpus[{k!r}] as chunks, n={len(v)})")
            break
L = list(chunks.values()) if isinstance(chunks, dict) else list(chunks)
print(f"chunks = {len(L)}")
print("chunk keys union:", sorted({k for c in L for k in c.keys()}))

sk = Counter(str(c.get("source_kind")) for c in L)
print("source_kind 分布:", dict(sk))
for kind in sk:
    ex = [c for c in L if str(c.get("source_kind")) == kind][:2]
    print(f"  例示 {kind}:")
    for c in ex:
        t = str(c.get("text", ""))[:90].replace("\n", " ")
        print(f"    doc_id={c.get('doc_id')} hash={c.get('hash')} :: {t}")
