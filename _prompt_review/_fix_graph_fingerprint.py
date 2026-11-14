# -*- coding: utf-8 -*-
"""修复 lore 图谱的指纹失配：**只重算实体名向量 + 更新指纹**，不重建图谱。

为什么不用 `build_graph.py --rebuild`
------------------------------------
`--rebuild` 会 `cache.clear()` + `gpath.unlink()`（先删图谱），再用 LLM 重新抽
461+54 = 515 个块。耗时以十分钟计，且中途失败图谱就没了。而实测的失配只发生在
**实体名向量**上：

    文件内   fingerprint = {embedder: "ollama:nomic-embed-text", embed_dim: 768}
    运行时   build_embedder() → name="ollama:bge-m3", _dim=1024
    校验处   graph_store.check_fingerprint() 要求 embedder 与 embed_dim 全中

实体图（3846 实体 / 3608 边 / 4114 别名）是 LLM 抽取产物，与嵌入器无关，没有理由
重抽。实体名向量只是在线链接（`_link_vector`）的兜底，重算即可。

行为影响
--------
修好后 `graph_search.GraphRegistry.get()` 不再因指纹失配返回 None，lore 图谱路
真正开始工作。`_cosine` 对维度不等返回 0.0 —— 所以修复前该路是**静默全零**：
向量兜底永远命中不了，只有精确/别名子串能进（本机 461 条 lore 里大多进不去）。
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

GRAPH = ROOT / "data" / "knowledge" / "graph_wu_ming_zhe.json"
BACKUP = ROOT / "data" / "knowledge" / "graph_wu_ming_zhe.json.bak_refp_20261023"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.config import get_settings
    from roleplay.core.knowledge.embedder import build_embedder
    from roleplay.core.knowledge.graph_store import GraphStore

    settings = get_settings()
    emb = build_embedder(settings)
    emb_name = str(getattr(emb, "name", ""))
    # bge-m3 的 _dim 是懒探测的（首次 embed 后才知道），先探一次
    emb.embed(["预热"])
    emb_dim = int(getattr(emb, "_dim", 0) or settings.embed_dim)
    print(f"[embedder] name={emb_name} dim={emb_dim}")

    store = GraphStore(GRAPH)
    if store.load_error:
        print(f"[error] 图谱加载失败：{store.load_error}")
        return 1
    old_fp = store.fingerprint
    print(f"[before] fingerprint={json.dumps(old_fp, ensure_ascii=False)}")
    entities = store.entities()
    print(f"[graph] 实体 {len(entities)} / 边 {len(store.all_edges())}")

    if not BACKUP.exists():
        print(f"[backup] 复制到 {BACKUP.name}（{GRAPH.stat().st_size} 字节）")
        shutil.copy2(GRAPH, BACKUP)
    else:
        print(f"[backup] 已存在，跳过：{BACKUP.name}")

    # 强制重算：清空全部旧向量，ensure_entity_vectors 只填「缺向量」的实体
    t0 = time.time()
    cleared = 0
    for ent in entities:
        if ent.get("vec"):
            store.set_entity_vec(str(ent["id"]), [])
            cleared += 1
    print(f"[clear] 清空 {cleared} 条旧向量")
    n = store.ensure_entity_vectors(emb)
    print(f"[embed] 重新嵌入 {n} 条（{time.time() - t0:.1f}s）")
    if n != len(entities):
        print(f"[error] 嵌入条数不符（{n}/{len(entities)}），不落盘以免留下半截向量")
        return 1

    store.set_fingerprint(
        embedder=emb_name,
        embed_dim=emb_dim,
        # 抽取用的 LLM 没变（本次不重抽），沿用旧指纹里的值
        extract_llm=str(old_fp.get("extract_llm") or ""),
    )
    store.save()
    if store.load_error:
        print(f"[error] 落盘被拒：{store.load_error}")
        return 1
    print(f"[write] {GRAPH.name} {GRAPH.stat().st_size} 字节")

    # 复验：重新从磁盘加载，检查指纹与向量维度
    again = GraphStore(GRAPH)
    fp = again.fingerprint
    print(f"[after] fingerprint={json.dumps(fp, ensure_ascii=False)}")
    ok_fp = again.check_fingerprint(emb_name, emb_dim)
    dims: dict[int, int] = {}
    for e in again.entities():
        dims[len(e.get("vec") or [])] = dims.get(len(e.get("vec") or []), 0) + 1
    print(f"[after] entities={len(again.entities())} edges={len(again.all_edges())} vec_dims={dims}")
    print(f"[after] check_fingerprint={ok_fp}")
    return 0 if ok_fp else 1


if __name__ == "__main__":
    raise SystemExit(main())
