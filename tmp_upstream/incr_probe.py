import sys, json, pathlib
sys.path.insert(0, "src")
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize
from compendium_rag.graph_store import GraphStore

s = get_settings(); chunks = P.load_chunks(s); cache = ExtractionCache(s.cache_dir)
g = GraphStore.load(s.graph_path)
print("before:", len(g.entities), len(g.edges))

# Build per-chunk extractions for the 1538 new-cached chunks only
extra = {}
for i, c in enumerate(chunks):
    for m in ("cn:deepseek-v4.1-flash", "cn:hy4flash-free"):
        raw = cache.get_raw(cache_key(c, m, PROMPT_VERSION))
        if raw is not None:
            extra[c.chunk_id] = normalize(c, raw)
            break
print("new extractions:", len(extra))
news = [c for c in chunks if c.chunk_id in extra]
# stats
ne = sum(len(e.entities) for e in extra.values()); nr = sum(len(e.relations) for e in extra.values())
print("new entities(raw names):", ne, "new relations:", nr)
# distinct names
names = {}
for e in extra.values():
    for x in e.entities: names.setdefault(x.name, 0); names[x.name]+=1
print("distinct new entity names:", len(names))
hit = sum(1 for n in names if g.resolve(n))
print("of which already resolvable in old graph:", hit)
json.dump({"chunks_with_extraction": len(extra)}, open("tmp_upstream/incr_pre.json","w"))
