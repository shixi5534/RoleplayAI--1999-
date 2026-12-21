"""构建与加载编排：语料 → 分块 → 云端抽取 → 图谱 → 向量索引。

每步都有独立落盘产物与指纹，支持断点续跑（抽取缓存命中即跳过）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .chunker import Chunk, chunk_corpus, chunks_stats
from .config import Settings, get_settings
from .corpus import corpus_fingerprint, corpus_stats, load_corpus, load_corpus_json, save_corpus
from .embedder import OllamaEmbedder
from .extract import (
    NORMALIZER_VERSION,
    PROMPT_VERSION,
    Extraction,
    ExtractionCache,
    cache_key,
    extract_chunk_raw,
    normalize,
)
from .graph_store import GraphStore, fingerprint_of
from .llm import CloudLLM
from .retriever import ChunkIndex, EntityVectorIndex, GraphRetriever

logger = logging.getLogger(__name__)

# 整批失败的致命错误特征：命中后停止后续调用（额度耗尽 / 网关不可达）
FATAL_MARKERS_RE = re.compile(r"额度已用尽|网关不可达|LLMQuotaExhausted|"
                              r"LLMGatewayUnreachable")


@dataclass
class BuildReport:
    chunks: int = 0
    extracted: int = 0
    cache_hits: int = 0
    failed: int = 0
    entities: int = 0
    edges: int = 0
    seconds: float = 0.0
    usage: dict = field(default_factory=dict)
    stages: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"chunks": self.chunks, "extracted": self.extracted,
                "cache_hits": self.cache_hits, "failed": self.failed,
                "entities": self.entities, "edges": self.edges,
                "seconds": round(self.seconds, 1), "usage": self.usage,
                "stages": self.stages}


# ── 阶段 1：语料 ──

def build_corpus(settings: Settings, write: bool = True) -> tuple[list, dict]:
    chapters = load_corpus(settings.source_dir, settings.categories)
    stats = corpus_stats(chapters)
    if write:
        settings.ensure_dirs()
        save_corpus(chapters, settings.corpus_path)
    return chapters, stats


def load_chapters(settings: Settings) -> list:
    if settings.corpus_path.exists():
        return load_corpus_json(settings.corpus_path)
    return load_corpus(settings.source_dir, settings.categories)


# ── 进程内解析缓存（2026-12-08）──
#
# **为什么需要**：`load_kb` → `load_chunks` → `load_chapters` 这条链每次都要
# 把 151 篇 .md 从头解析一遍（实测 1.55 s / 次）。测试套件里有 5 个用例各自
# `load_kb()` 一次，白烧约 8 s；评测脚本连续检索时同样每建一次 KB 就重解析。
#
# **为什么按 mtime 而不是"只缓存一次"**：语料文件可能在同进程内被重建
# （`build_corpus(write=True)` 之后立刻读回来验证，就是本文件自己的用法）。
# 纯永久缓存会让"写完读回来"读到旧数据——那是正确性事故，不是性能问题。
# 故键 = (corpus_path, mtime_ns, size)；三者任一变化就重新解析。
#
# **为什么缓存键还要含 categories/source_dir**：无 corpus_path 时走
# `load_corpus(source_dir, categories)`，不同类别集合产出不同结果。
#
# **为什么缓存"只读副本"而不是原对象**：`Chapter` 是 dataclass，调用方可能
# 就地修改（`chunk_corpus` 不修改，但外部脚本未必）。这里返回 `copy.deepcopy`
# 太贵（151 篇 × 数千行），改为在文档里明确契约：**调用方不得就地修改返回值**，
# 并只缓存"从磁盘反序列化出来的"那一份（它本来就是一次性产物）。
#
# 上限 4 条：生产路径只有"真实 data_dir"与测试的若干临时目录，4 足够且
# 防止测试间无限累积（每条缓存约 10 MB 的内存对象图）。
_CHAPTER_CACHE: dict[tuple, list] = {}
_CHAPTER_CACHE_MAX = 4


def _corpus_cache_key(settings: Settings) -> tuple | None:
    """返回语料缓存键；无法确定（文件不存在/stat 失败）时返回 None（不缓存）。"""
    p = settings.corpus_path
    try:
        st = p.stat()
    except OSError:
        return None
    return (str(p), st.st_mtime_ns, st.st_size)


def load_chapters_cached(settings: Settings) -> list:
    """`load_chapters` 的带缓存版本（语义相同，只在未变化时复用解析结果）。

    调用方**不得就地修改**返回值——它是共享对象。
    """
    if not settings.corpus_path.exists():
        # 无落盘语料：必须现场解析源目录。这条路径无法用 mtime 判失效
        # （源目录有很多文件），故**不缓存**，保持与 load_chapters 完全一致。
        return load_corpus(settings.source_dir, settings.categories)
    key = _corpus_cache_key(settings)
    if key is None:
        return load_corpus_json(settings.corpus_path)
    hit = _CHAPTER_CACHE.get(key)
    if hit is not None:
        return hit
    chapters = load_corpus_json(settings.corpus_path)
    if len(_CHAPTER_CACHE) >= _CHAPTER_CACHE_MAX:
        _CHAPTER_CACHE.pop(next(iter(_CHAPTER_CACHE)))
    _CHAPTER_CACHE[key] = chapters
    return chapters


def clear_chapter_cache() -> None:
    """清空语料解析缓存（测试 / 配置热切换用；生产不需要）。"""
    _CHAPTER_CACHE.clear()


def load_chunks(settings: Settings) -> list[Chunk]:
    """重建分块（确定性，无需落盘；如需落盘见 save_chunks）。

    走 `load_chapters_cached`：分块本身是纯函数（同一 chapters + settings 必得
    同一 chunks），故语料未变时省掉的是"重新解析 151 篇 md"这 1.5 s。
    **不复用 chunks 结果**：`chunk_corpus` 只花 ~90 ms，缓存它引入的失效面
    （settings 的任何字段都可能影响分块）远大于收益。
    """
    return chunk_corpus(load_chapters_cached(settings), settings)


def save_chunks(chunks: list[Chunk], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(
        {"schema": "compendium_rag.chunks/v1",
         "stats": chunks_stats(chunks),
         "chunks": [c.to_dict() for c in chunks]},
        ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_chunks_json(path: Path) -> list[Chunk]:
    d = json.loads(path.read_text(encoding="utf-8"))
    return [Chunk.from_dict(c) for c in d.get("chunks", [])]


# ── 阶段 2：云端抽取 ──

async def extract_all(settings: Settings, chunks: list[Chunk],
                      limit: int | None = None,
                      progress_every: int = 50) -> tuple[dict[str, Extraction],
                                                         BuildReport]:
    """并发抽取全部块。缓存命中直接复用**模型原始输出**并本地归一化。

    关键设计：缓存存 raw、归一化在读取时做 —— 调整去噪规则不需要重新问模型
    （见 ``ExtractionCache`` 的说明）。
    """
    settings.ensure_dirs()
    cache = ExtractionCache(settings.cache_dir)
    report = BuildReport(chunks=len(chunks))
    work = chunks[:limit] if limit else chunks

    if not settings.llm_api_key:
        raise RuntimeError("缺少 CMPRAG_LLM_API_KEY / ROLEPLAY_LLM_API_KEY，无法调用云端")

    results: dict[str, Extraction] = {}
    todo: list[tuple[Chunk, str]] = []
    for c in work:
        key = cache_key(c, settings.llm_model, PROMPT_VERSION)
        raw = cache.get_raw(key)
        if raw is not None:
            results[c.chunk_id] = normalize(c, raw)
            report.cache_hits += 1
        else:
            todo.append((c, key))

    logger.info("抽取：总块=%d 缓存命中=%d 待抽取=%d 模型=%s 并发=%d",
                len(work), report.cache_hits, len(todo),
                settings.llm_model, settings.llm_concurrency)

    t0 = time.time()
    llm_usage: dict = {}
    if todo:
        async with CloudLLM(
            base_url=settings.llm_base_url, api_key=settings.llm_api_key,
            model=settings.llm_model, temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens, timeout=settings.llm_timeout,
            concurrency=settings.llm_concurrency,
            max_retries=settings.llm_max_retries,
        ) as llm:
            done = 0
            quota_stop = False
            lock = asyncio.Lock()

            async def one(chunk: Chunk, key: str) -> None:
                nonlocal done, quota_stop
                if quota_stop:
                    # 额度已耗尽：剩余块直接跳过，不再发起调用
                    async with lock:
                        results[chunk.chunk_id] = Extraction(
                            ok=False, error="quota_exhausted")
                        done += 1
                    return
                raw, err = await extract_chunk_raw(llm, chunk)
                ex = normalize(chunk, raw) if raw is not None \
                    else Extraction(ok=False, error=err)
                async with lock:
                    results[chunk.chunk_id] = ex
                    if raw is not None:
                        cache.put_raw(key, raw)
                    if not ex.ok and FATAL_MARKERS_RE.search(ex.error or ""):
                        quota_stop = True
                    done += 1
                    if progress_every and done % progress_every == 0:
                        el = time.time() - t0
                        rate = done / el if el else 0
                        eta = (len(todo) - done) / rate if rate else 0
                        logger.info("  抽取进度 %d/%d（%.1f 块/秒，剩余约 %.0f 秒）",
                                    done, len(todo), rate, eta)

            await asyncio.gather(*(one(c, k) for c, k in todo))
            llm_usage = llm.usage_summary()
            if quota_stop:
                report.stages["quota_exhausted"] = True
                ok_n = sum(1 for c, _ in todo if results.get(c.chunk_id)
                           and results[c.chunk_id].ok)
                logger.error(
                    "抽取因**整批性故障**提前结束（额度耗尽或网关不可达）："
                    "本次成功 %d / 待抽取 %d。已成功部分已落缓存，"
                    "排除故障后重跑 build 可**续传**（已完成块零成本跳过）。",
                    ok_n, len(todo))

    report.extracted = sum(1 for c, _ in todo if results.get(c.chunk_id)
                           and results[c.chunk_id].ok)
    report.failed = sum(1 for c, _ in todo
                        if not (results.get(c.chunk_id) and results[c.chunk_id].ok))
    report.seconds = time.time() - t0
    report.usage = llm_usage
    report.stages["extract"] = {"todo": len(todo), "cache_hits": report.cache_hits}
    return results, report


def extraction_summary(results: dict[str, Extraction]) -> dict:
    ok = sum(1 for e in results.values() if e.ok)
    ents = sum(len(e.entities) for e in results.values())
    rels = sum(len(e.relations) for e in results.values())
    empty = sum(1 for e in results.values()
                if e.ok and not e.entities and not e.relations)
    return {"chunks": len(results), "ok": ok, "failed": len(results) - ok,
            "entities_raw": ents, "relations_raw": rels, "empty": empty,
            "avg_entities": round(ents / max(1, ok), 2),
            "avg_relations": round(rels / max(1, ok), 2)}


# ── 阶段 3：图谱 ──

def build_graph(settings: Settings, chunks: list[Chunk],
                results: dict[str, Extraction]) -> tuple[GraphStore, dict]:
    fp = fingerprint_of(corpus_fingerprint(load_chapters(settings)),
                        settings.llm_model, PROMPT_VERSION, settings.chunk_chars,
                        NORMALIZER_VERSION)
    g = GraphStore(fingerprint=fp, normalizer=NORMALIZER_VERSION)
    per_chunk = [(c.chunk_id, results.get(c.chunk_id)) for c in chunks]
    stats = g.build_from_extractions(
        per_chunk, min_confidence=settings.edge_min_confidence)
    return g, stats


def safe_save_graph(graph: GraphStore, path: Path,
                    existing: Path | None = None) -> tuple[bool, str]:
    """**拒绝用空图覆盖已有非空图谱**。

    事故背景：一次 `build` 在抽取缓存为空（额度耗尽/缓存被清）的情况下，
    仍然走到构图阶段并以 0 实体覆盖了之前 2096 实体的 `graph.json`。
    构建链路的任何一环失败都不应毁掉已有产物，因此这里做最后一道保护：
    新图为空而旧图非空时，**不写盘**并返回原因。
    """
    existing = existing or path
    if not graph.entities and existing.exists():
        try:
            prev = json.loads(existing.read_text(encoding="utf-8"))
            n_prev = len(prev.get("entities") or [])
        except (OSError, ValueError):
            n_prev = 0
        if n_prev > 0:
            return False, (f"拒绝写入：新图谱为 0 实体，而现有图谱有 {n_prev} "
                           f"个实体（很可能是抽取缓存为空导致的空图）")
    graph.save(path)
    return True, "ok"


# ── 阶段 4：向量索引 ──

async def build_indexes(settings: Settings, chunks: list[Chunk],
                        graph: GraphStore) -> dict:
    """块向量索引 + 实体名向量索引（本地 bge-m3）。"""
    out: dict = {}
    async with OllamaEmbedder(settings.embed_base_url, settings.embed_model,
                              settings.embed_timeout, concurrency=4) as emb:
        dim = await emb.probe()
        out["embed_dim"] = dim
        out["embed_model"] = settings.embed_model

        # 块向量：文本前缀章节语境，提升语义区分度
        texts = [f"{c.chapter_title}｜{c.scene_title}\n{c.text}" if c.scene_title
                 else f"{c.chapter_title}\n{c.text}" for c in chunks]
        t0 = time.time()
        vecs = await emb.embed(texts)
        out["chunk_vectors"] = len(vecs)
        out["chunk_embed_seconds"] = round(time.time() - t0, 1)
        ChunkIndex.build([c.chunk_id for c in chunks], vecs).save(settings.index_path)

        # 实体名向量
        eids = list(graph.entities.keys())
        names = [graph.entities[e].name for e in eids]
        t0 = time.time()
        evecs = await emb.embed(names) if names else []
        out["entity_vectors"] = len(evecs)
        out["entity_embed_seconds"] = round(time.time() - t0, 1)
        if evecs:
            EntityVectorIndex.build(eids, names, evecs).save(
                settings.data_dir / "entity_index.npz")
    return out


def rebuild_from_cache(settings: Settings,
                       chunks: list[Chunk]) -> tuple[GraphStore, dict, dict]:
    """**只用本地缓存**重建图谱（零云端调用）。

    因为 ``ExtractionCache`` 存的是模型原始输出，归一化与构图都是本地后处理，
    所以调整去噪规则 / 实体归并规则后，可以用这个函数立即重建图谱，
    无需重新调用模型。返回 (graph, 图谱统计, 缓存命中统计)。
    """
    cache = ExtractionCache(settings.cache_dir)
    results: dict[str, Extraction] = {}
    missing = 0
    for c in chunks:
        raw = cache.get_raw(cache_key(c, settings.llm_model, PROMPT_VERSION))
        if raw is None:
            missing += 1
            continue
        results[c.chunk_id] = normalize(c, raw)
    graph, stats = build_graph(settings, chunks, results)
    info = {"chunks": len(chunks), "cached": len(results),
            "missing": missing, "cache_hits": cache.hits}
    return graph, stats, info


# ── 加载（查询侧）──

class KnowledgeBase:
    """已构建库的查询入口。"""

    def __init__(self, settings: Settings, graph: GraphStore, chunks: list[Chunk],
                 chunk_index: ChunkIndex | None, entity_index: EntityVectorIndex | None):
        self.settings = settings
        self.graph = graph
        self.chunks = chunks
        self.retriever = GraphRetriever(graph, chunks, chunk_index, entity_index)

    @property
    def chunk_index(self) -> ChunkIndex | None:
        return self.retriever.chunk_index

    @property
    def entity_index(self) -> EntityVectorIndex | None:
        return self.retriever.entity_index

    async def retrieve(self, query: str, top_k: int | None = None,
                       use_vector: bool = True,
                       pool_top_n: int | None = None,
                       vector_min_score: float | None = None,
                       want_pool: bool = False) -> dict:
        """异步检索（需要嵌入时用本地 Ollama）。

        ``top_k`` 只控**输出条数**（G1）；``pool_top_n`` 控融合候选池宽度，
        ``None`` = 按 ``max(top_k*4,24)`` 推导（等价旧行为）。
        ``vector_min_score`` = 向量余弦下限，``None``（默认）= 关闭（G2）。
        ``want_pool=True`` 时结果里额外带 ``evidence_pool``（全池）。
        """
        s = self.settings
        qvec = None
        ent_hits = None
        if use_vector:
            try:
                async with OllamaEmbedder(s.embed_base_url, s.embed_model,
                                          s.embed_timeout) as emb:
                    qvec = await emb.embed_one(query)
                    if self.entity_index is not None:
                        ent_hits = self.entity_index.search(qvec, s.entity_link_top)
            except Exception as exc:  # noqa: BLE001
                logger.warning("嵌入不可用，退化为纯符号检索：%s", exc)
                qvec = None
                ent_hits = None
        res = self.retriever.retrieve(
            query, qvec, top_k=top_k or s.top_k,
            entity_link_top=s.entity_link_top,
            seed_threshold=s.seed_score_threshold,
            entity_vec_hits=ent_hits,
            weights={"graph": s.graph_weight, "mention": 1.0,
                     "vector": s.vector_weight},
            lex_weight=s.lex_weight, lex_top=s.lex_top, lex_first=s.lex_first,
            rrf_k=s.rrf_k, ppr_damping=s.ppr_damping, ppr_max_iter=s.ppr_max_iter,
            graph_max_edges=s.graph_max_edges,
            # G1：池宽与输出数解耦。None → 按 max(top_k*4,24) 推导（等价旧行为）。
            pool_top_n=pool_top_n if pool_top_n is not None else s.retrieval_pool_top_n,
            # G2：向量余弦下限。None（默认）→ 完全关闭，逐结果与改造前一致。
            vector_min_score=(vector_min_score if vector_min_score is not None
                              else s.retrieval_vector_min_score),
            want_pool=want_pool)
        return res.to_dict()

    def context(self, query_res: dict, top_k: int | None = None) -> str:
        from .retriever import Evidence, RetrievalResult, Seed
        rr = RetrievalResult(query=query_res.get("query", ""))
        rr.seeds = [Seed(s["eid"], s["name"], s["score"], s["how"])
                    for s in query_res.get("seeds", [])]
        rr.edges = [(e["src"], e["relation"], e["dst"], e["edge_score"])
                    for e in query_res.get("edges", [])]

        def _ev(e: dict) -> Evidence:
            # 关键字构造（计划 §4 遗漏 #2）：原先按位置传 5 个参数，
            # Evidence 一旦加字段/调序就会**静默错位**（把 reasons 塞进
            # graph_score 之类）。关键字构造让缺字段回落到默认值、多字段报错。
            return Evidence(chunk_id=e["chunk_id"], score=e["score"],
                            channels=e.get("channels", {}),
                            graph_score=e.get("graph_score", 0.0),
                            reasons=e.get("reasons", []))

        rr.evidence = [_ev(e) for e in query_res.get("evidence", [])]
        if query_res.get("evidence_pool") is not None:
            rr.evidence_pool = [_ev(e) for e in query_res["evidence_pool"]]
        s = self.settings
        return self.retriever.context(rr, top_k=top_k or s.top_k,
                                      max_chars=s.context_max_chars)


def load_kb(settings: Settings | None = None) -> KnowledgeBase:
    """加载已构建的库。缺图谱/索引时给出明确报错。"""
    s = settings or get_settings()
    if not s.graph_path.exists():
        raise FileNotFoundError(
            f"图谱不存在：{s.graph_path}（先运行 build）")
    graph = GraphStore.load(s.graph_path)
    chunks = load_chunks(s)
    ci = ChunkIndex.load(s.index_path) if s.index_path.exists() else None
    ep = s.data_dir / "entity_index.npz"
    ei = EntityVectorIndex.load(ep) if ep.exists() else None
    return KnowledgeBase(s, graph, chunks, ci, ei)


def verify_fingerprint(settings: Settings, graph: GraphStore) -> tuple[bool, str]:
    corpus_fp = corpus_fingerprint(load_chapters(settings))
    fp = fingerprint_of(corpus_fp, settings.llm_model, PROMPT_VERSION,
                        settings.chunk_chars, NORMALIZER_VERSION)
    ok, why = graph.check_fingerprint(fp)
    if ok:
        return True, why
    # 归一化版本入指纹之前落盘的旧图：用 legacy 四要素指纹放行，但必须**说出来**。
    # 否则 n1 图与 n2 图会被当成同一张——审查期实测过这个盲区（改归一化、图内容
    # 全变、指纹不动）。
    legacy = fingerprint_of(corpus_fp, settings.llm_model, PROMPT_VERSION,
                            settings.chunk_chars)
    if not graph.normalizer and graph.fingerprint == legacy:
        return True, (f"ok（legacy 指纹：该图落盘于 NORMALIZER_VERSION 入指纹之前，"
                      f"归一化版本未知；重建后将标记为 {NORMALIZER_VERSION}）")
    return False, why
