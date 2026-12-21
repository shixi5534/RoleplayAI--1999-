import sys, json
sys.path.insert(0, "src"); sys.path.insert(0, "tmp_upstream")
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize

s = get_settings(); ch = P.load_chunks(s); c = ExtractionCache(s.cache_dir)

def best_raw(x):
    for m in ("cn:deepseek-v4.1-flash", "cn:hy4flash-free"):
        r = c.get_raw(cache_key(x, m, PROMPT_VERSION))
        if r is not None:
            return m, r
    return None, None

zero = []; good = 0; tot_e = tot_r = 0
for x in ch:
    m, raw = best_raw(x)
    if raw is None: continue
    ex = normalize(x, raw)
    tot_e += len(ex.entities); tot_r += len(ex.relations)
    if ex.relations: good += 1
    else: zero.append((x.chunk_id, m, len(ex.entities)))
print("chunks with rel>0:", good, " zero-rel:", len(zero))
print("total entities", tot_e, "total relations", tot_r)
print("zero sample:", zero[:10])
json.dump([z[0] for z in zero], open("tmp_upstream/zero_rel_chunks.json","w",encoding="utf-8"), ensure_ascii=False)
