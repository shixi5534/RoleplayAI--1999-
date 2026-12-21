import sys, json
sys.path.insert(0, "src")
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize
from compendium_rag.graph_store import GraphStore

s = get_settings(); chunks = P.load_chunks(s); cache = ExtractionCache(s.cache_dir)
g = GraphStore.load(s.graph_path)

# Build new-only graph again to inspect collisions
new_ext = {}
for c in chunks:
    for m in ("cn:deepseek-v4.1-flash", "cn:hy4flash-free"):
        raw = cache.get_raw(cache_key(c, m, PROMPT_VERSION))
        if raw is not None: new_ext[c.chunk_id] = normalize(c, raw); break
gnew = GraphStore(fingerprint="", normalizer=NORMALIZER_VERSION if False else "")
from compendium_rag.extract import NORMALIZER_VERSION
gnew.normalizer = NORMALIZER_VERSION
gnew.build_from_extractions([(c.chunk_id, new_ext.get(c.chunk_id)) for c in chunks if c.chunk_id in new_ext], min_confidence=s.edge_min_confidence)
coll = []
for eid, ent in gnew.entities.items():
    ex = g.resolve(eid) or g.resolve(ent.name)
    if ex: coll.append((eid, ent.name, ex, g.entities[ex].name, ent.type, g.entities[ex].type))
print("collisions:", len(coll))
for c in coll[:15]: print(c)
# random sample
import random; random.seed(0)
for c in random.sample(coll, min(10,len(coll))): print("sample", c)
