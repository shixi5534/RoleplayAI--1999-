import sys, json, pathlib, shutil, time
sys.path.insert(0, "src")
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize
from compendium_rag.graph_store import GraphStore, fingerprint_of
from compendium_rag.corpus import corpus_fingerprint
from compendium_rag.extract import NORMALIZER_VERSION

s = get_settings(); chunks = P.load_chunks(s); cache = ExtractionCache(s.cache_dir)
g = GraphStore.load(s.graph_path)
print("before:", len(g.entities), len(g.edges))

# per-chunk extraction for the 1538 new-cached chunks
new_ext = {}
for c in chunks:
    for m in ("cn:deepseek-v4.1-flash", "cn:hy4flash-free"):
        raw = cache.get_raw(cache_key(c, m, PROMPT_VERSION))
        if raw is not None:
            new_ext[c.chunk_id] = normalize(c, raw); break
print("new ext:", len(new_ext))

# 1) build graph for the new chunks only (fresh GraphStore, same machinery)
gnew = GraphStore(fingerprint="", normalizer=NORMALIZER_VERSION)
per = [(c.chunk_id, new_ext.get(c.chunk_id)) for c in chunks if c.chunk_id in new_ext]
st = gnew.build_from_extractions(per, min_confidence=s.edge_min_confidence)
print("new-only graph:", st["entities"], st["edges"], "isolated:", st["isolated_entities"])

# 2) merge: existing graph is authoritative for existing entity ids.
#    - new entity names that collide with existing alias_index -> map onto existing eid
#    - otherwise add as new entity
name2eid = dict(g.alias_index)  # alias -> eid
added_e = added_edge = 0
for eid, ent in gnew.entities.items():
    ex = g.resolve(eid) or g.resolve(ent.name)
    if ex:
        # merge into existing: union aliases, keep its canonical name
        tgt = g.entities[ex]
        for a in ent.aliases + [eid]:
            if a and a != tgt.name and a not in tgt.aliases and a not in g.alias_index:
                tgt.aliases.append(a); g.alias_index[a] = ex
        continue
    # new entity
    ne = ent.__class__(eid=eid, name=ent.name, type=ent.type, aliases=list(ent.aliases), desc=ent.desc,
                       mentions=ent.mentions, chunk_ids=list(ent.chunk_ids))
    g.entities[eid] = ne
    g.alias_index.setdefault(eid, eid)
    for a in ne.aliases: g.alias_index.setdefault(a, eid)
    added_e += 1

# edges: remap through name2eid/resolve
idx = {e.key: e for e in g.edges}
for e in gnew.edges:
    s_e = g.resolve(e.src) or e.src
    d_e = g.resolve(e.dst) or e.dst
    if s_e not in g.entities or d_e not in g.entities or s_e == d_e: continue
    k = (s_e, e.relation, d_e)
    if k in idx:
        old = idx[k]; old.count += e.count
        old.confidence = max(old.confidence, e.confidence)
        for cid in e.chunk_ids:
            if cid not in old.chunk_ids: old.chunk_ids.append(cid)
        if not old.evidence and e.evidence: old.evidence = e.evidence
    else:
        from compendium_rag.graph_store import Edge
        ne = Edge(src=s_e, dst=d_e, relation=e.relation, confidence=e.confidence, evidence=e.evidence,
                  chunk_ids=list(e.chunk_ids), count=e.count)
        g.edges.append(ne); idx[k] = ne; added_edge += 1
print("after merge: entities", len(g.entities), "edges", len(g.edges), "added_e", added_e, "added_edge", added_edge)
