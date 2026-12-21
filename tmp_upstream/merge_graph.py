import sys, json, time
sys.path.insert(0, "src")
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize, NORMALIZER_VERSION
from compendium_rag.graph_store import GraphStore, Edge, fingerprint_of
from compendium_rag.corpus import corpus_fingerprint

s = get_settings(); chunks = P.load_chunks(s); cache = ExtractionCache(s.cache_dir)
g = GraphStore.load(s.graph_path)
before = (len(g.entities), len(g.edges))

new_ext = {}
for c in chunks:
    for m in ("cn:deepseek-v4.1-flash", "cn:hy4flash-free"):
        raw = cache.get_raw(cache_key(c, m, PROMPT_VERSION))
        if raw is not None:
            new_ext[c.chunk_id] = normalize(c, raw); break

# Step 1: graph over new chunks only
gnew = GraphStore(normalizer=NORMALIZER_VERSION)
per = [(c.chunk_id, new_ext.get(c.chunk_id)) for c in chunks if c.chunk_id in new_ext]
gnew.build_from_extractions(per, min_confidence=s.edge_min_confidence)
print("new-only graph:", len(gnew.entities), len(gnew.edges))

# Step 2: merge into existing graph (existing eids are authoritative)
added_e = merged_e = added_edge = merged_edge = 0
for eid, ent in gnew.entities.items():
    ex = g.resolve(eid) or g.resolve(ent.name)
    if ex:
        tgt = g.entities[ex]
        # union aliases (only if not claimed)
        for a in list(ent.aliases) + [eid]:
            if a and a != tgt.name and a not in tgt.aliases and a not in g.alias_index:
                tgt.aliases.append(a); g.alias_index[a] = ex
        merged_e += 1
        continue
    e = Edge.__mro__  # noqa
    from compendium_rag.graph_store import Entity
    g.entities[eid] = Entity(eid=eid, name=ent.name, type=ent.type, aliases=list(ent.aliases),
                             desc=ent.desc, mentions=ent.mentions, chunk_ids=list(ent.chunk_ids))
    g.alias_index.setdefault(eid, eid)
    for a in ent.aliases: g.alias_index.setdefault(a, eid)
    added_e += 1

idx = {e.key: e for e in g.edges}
for e in gnew.edges:
    se = g.resolve(e.src) or e.src
    de = g.resolve(e.dst) or e.dst
    if se not in g.entities or de not in g.entities or se == de: continue
    k = (se, e.relation, de)
    if k in idx:
        old = idx[k]; old.count += e.count
        old.confidence = max(old.confidence, e.confidence)
        for cid in e.chunk_ids:
            if cid not in old.chunk_ids: old.chunk_ids.append(cid)
        if not old.evidence and e.evidence: old.evidence = e.evidence
        merged_edge += 1
    else:
        ne = Edge(src=se, dst=de, relation=e.relation, confidence=e.confidence, evidence=e.evidence,
                  chunk_ids=list(e.chunk_ids), count=e.count)
        g.edges.append(ne); idx[k] = ne; added_edge += 1
print("merged:", added_e, "added entities,", merged_e, "collided;", added_edge, "new edges,", merged_edge, "merged edges")
print("after:", len(g.entities), len(g.edges))

# fingerprint: corpus changed → recompute, record model as mixed marker
fp = fingerprint_of(corpus_fingerprint(P.load_chapters(s)), s.llm_model, PROMPT_VERSION, s.chunk_chars, NORMALIZER_VERSION)
g.fingerprint = fp
g.normalizer = NORMALIZER_VERSION
g.save(s.graph_path)
print("saved graph; fingerprint", fp)
json.dump({"before": before, "after": [len(g.entities), len(g.edges)], "added_e": added_e,
           "merged_e": merged_e, "added_edge": added_edge, "merged_edge": merged_edge,
           "fingerprint": fp}, open("tmp_upstream/merge_stats.json","w",encoding="utf-8"), ensure_ascii=False)
