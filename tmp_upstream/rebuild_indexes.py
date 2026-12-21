import sys, asyncio, time
sys.path.insert(0, "src")
import numpy as np
from pathlib import Path
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.embedder import OllamaEmbedder
from compendium_rag.retriever import ChunkIndex, EntityVectorIndex
from compendium_rag.graph_store import GraphStore

s = get_settings(); chunks = P.load_chunks(s); g = GraphStore.load(s.graph_path)
ci = ChunkIndex.load(s.index_path)
ei = EntityVectorIndex.load(s.data_dir / "entity_index.npz")
print("chunk_index before:", ci.size, "entity_index before:", len(ei.eids), "graph ents:", len(g.entities))

async def main():
    async with OllamaEmbedder(s.embed_base_url, s.embed_model, s.embed_timeout, concurrency=4) as emb:
        dim = await emb.probe(); print("dim", dim)
        # 1) chunk index: keep old rows, embed the missing chunk ids only
        have = set(ci.chunk_ids)
        missing = [c for c in chunks if c.chunk_id not in have]
        print("chunk ids to embed:", len(missing))
        texts = [(f"{c.chapter_title}｜{c.scene_title}\n{c.text}" if c.scene_title else f"{c.chapter_title}\n{c.text}") for c in missing]
        t0 = time.time()
        vecs = await emb.embed(texts)
        print("embedded", len(vecs), "in", round(time.time()-t0,1), "s")
        m = np.asarray(vecs, dtype=np.float32)
        m = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
        # order: chunks order = old (3695) + new (same as ci order? ci.chunk_ids == chunks[:3695])
        all_ids = list(ci.chunk_ids) + [c.chunk_id for c in missing]
        all_mat = np.vstack([ci.matrix, m])
        ChunkIndex(all_ids, all_mat).save(s.index_path)
        print("chunk_index saved:", len(all_ids), all_mat.shape)

        # 2) entity index: full rebuild (entity set changed)
        eids = list(g.entities.keys()); names = [g.entities[e].name for e in eids]
        t0 = time.time()
        evecs = await emb.embed(names)
        print("embedded entities", len(evecs), "in", round(time.time()-t0,1), "s")
        EntityVectorIndex.build(eids, names, evecs).save(s.data_dir / "entity_index.npz")
        print("entity_index saved:", len(eids))

asyncio.run(main())
