import sys, json, pathlib
sys.path.insert(0, "src"); sys.path.insert(0, "tmp_upstream")
import struct_new_cache as S
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION, normalize

s = get_settings(); ch = P.load_chunks(s); c = ExtractionCache(s.cache_dir)
n = 0; zero = []
for x in ch:
    for m in ("cn:hy4flash-free", "cn:deepseek-v4.1-flash"):
        k = cache_key(x, m, PROMPT_VERSION)
        p = pathlib.Path(c._path(k))
        if not p.exists(): continue
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("struct_v") != "s1": continue
        src = d.get("raw_before_struct") or d.get("raw")
        if m == "cn:deepseek-v4.1-flash" and d.get("raw_before_struct") is None:
            continue
        canon, meta = S._convert_one(src)
        d["raw"] = canon
        tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); tmp.replace(p)
        n += 1
        ex = normalize(x, canon)
        if not ex.relations: zero.append((x.chunk_id, m, len(ex.entities), len(ex.relations)))
print("reconverted:", n, "zero-rel:", len(zero))
for z in zero[:15]: print(z)
