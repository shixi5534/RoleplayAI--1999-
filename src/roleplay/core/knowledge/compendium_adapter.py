"""图 RAG（compendium_rag）检索适配层 —— roleplay 侧的**唯一**接线点。

与 ``graph_search.py``（lore 知识图谱）的区别：本层不查 ``lore_<cid>`` 向量库，
而是直接吃 ``data/compendium_rag`` 里的**剧本原文语料**（151 章 / 3,695 块 / 11.5 MB
关系图），把「她亲历过的场景原文」整块喂给模型。

链路（_prompt_review/图RAG切换与提示词改造计划.md §3、§5）::

    query ──► ① 实体链接（GraphRetriever.link：别名精确，长名优先）
          ──► ② 门控（零种子则关门；种子类型必须在白名单内）
          ──► ③ 双种子锚定（query 种子 + 角色种子，role_weight 降权）
          ──► ④ PPR 图通道 + 提及通道 → RRF 融合（池宽 rerank_pool）
          ──► ⑤ 两级重排：先「切题」（正文含种子名），再「在场」（grade 2/1/0）
          ──► ⑥ 分数重映射到 0.6–1.0 + 转 RetrievedChunk

为什么必须重映射分数：compendium 侧输出的是 RRF 原始分（``1/(k+rank)`` 累加，
实测 0.015–0.033），直接进 ``persona_prompt.MIN_CONTEXT_SCORE=0.05`` 会被**全砍**。
重映射后与剧情层（``plot_graph``）同一分数带，口径一致。

为什么必须单独成组：``persona_prompt._score_group`` 默认把未知通道归入
``"vector"``，那会和 461 条 lore 资料块争同一个 ``RELATIVE_SCORE_GATE=0.85``
相对门，整条通道被误杀。本层返回的块 ``via="cmprag"``，在该函数里有独立分组。

为什么必须单独预算：单块均 918 字，``graph_context_max_chars=1200`` 只装得下 1 块；
本层用 ``compendium_context_max_chars``（默认 2800 ≈ 3 块）独立计量，不动 graph_*。

为什么「在场」不能当**硬主键**（计划 §3 A3 原始设计的缺陷，2026-10-23 实测修正）：
她只占全部语料的 1.98%，却出现在 74.7% 的图谱关联块里 —— 即「跟她有关」几乎恒为真，
grade=2 根本不具区分力。把 grade 当全池排序主键时，池底任意一个 grade=2 块都会
跳到最前，把 RRF 名次整段作废。实测 `77号公路那天到底发生了什么？`：全语料只有 8 块
提到这条公路（7 块 grade=0、1 块 grade=1），而 grade 硬排取走了 RRF 第 13 名的
「复乐园」，注入的 3 块里连「77号公路」四个字都没有 —— 模型于是用人设先验编造
「那天死了一个女孩，叫凯拉」，正是本层块头明令禁止的（「只能讲片段里谁说了什么」）。

故改为**两级**：先「切题」（正文含种子实体名），只在切题块内部按 grade 排序；
切题集为空（模型拿不到任何原文依据）时才退回全池，由块头的「你当时不在场，
只能当作听来的讲」兜住。切题扫描是全语料子串匹配，实测 6–9ms。

降级（零回归）：开关关闭 / 数据目录缺失 / 依赖导入失败 / 任何异常
→ 返回空列表，编排器静默跳过，提示词与改造前**逐字节一致**。
``src/compendium_rag`` 一行未改（隔离契约见 tests/compendium_rag/test_independence.py）。
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..types import RetrievedChunk

logger = logging.getLogger(__name__)

# 门控类型白名单（graph.json 里的中文类型名，实测分布见计划 §1.2）。
# 只靠「种子非空」不够：`推荐个电影呗` 会链接到 `电影`[概念]（mentions=3）、
# `苹果手机怎么充电` 会链接到 `苹果`[物品]（mentions=1），两者都必须被拦下。
GATE_ENTITY_TYPES = frozenset({"角色", "地点", "事件", "组织"})

# 物品/概念类的**专名逃逸**：计划 §3 A1 的实测表把 `飞蛾`[物品] 也标为应开门控
# （它确实是语料里的代号，不是随口说的日常词），但同一节的规则写的是纯类型白名单
# ——两者不一致。用「语料里被提及的次数」当判据把两类分开，实测分界很干净：
#   `飞蛾`[物品] mentions=5  应开（代号）
#   `电影`[概念] mentions=3  应关（日常词）
#   `苹果`[物品] mentions=1  应关（日常词）
# 阈值取 5：语料共 3,695 块，被提 5 次以上才算站得住的专名。
GATE_OTHER_TYPES = frozenset({"物品", "概念"})
GATE_OTHER_MIN_MENTIONS = 5

# 切题候选上限：种子若为高频实体（维尔汀 全语料 829 块、暴雨 504 块），
# 候选集会很大；超过上限时按通道分截断，防病态放大（实测正常查询远低于此值）。
TOPICAL_CAP = 400

# PPR 迭代轮数上限。compendium_rag 默认 50 轮，但那是纯 Python 幂迭代 × 7,033 节点
# × 27,110 边，实测单次 2.8s —— 对话主链路等不起。tol=1e-6 在此规模上几乎不会
# 提前收敛，所以轮数直接决定耗时。实测（12 条查询 × 5 种轮数）：15 轮与 50 轮的
# top-3 逐块**完全一致（12/12）**，10 轮 11/12，5 轮 10/12。取 15 轮：检索从
# 2.8s 降到 ~840ms，且没有观察到任何质量差异。
PPR_MAX_ITER = 15

# 分数重映射带（与 plot_graph.py 的 FUSE_MIN_SCORE=0.6 同口径）：
# top1 恒 1.0，其余按 raw 比例落在 0.6–1.0，既能过 MIN_CONTEXT_SCORE，
# 又不会和 lore 向量块的尺度混同。
SCORE_BASE = 0.6
SCORE_SPAN = 0.4


def role_names_from_card(card) -> set[str]:
    """角色卡 → 「她」的全部称呼集合。

    读 ``CharacterCard.entity_aliases``（``{"图谱实体名": [变体, ...]}``），
    返回所有变体 + 图谱实体名本身的并集。空/None → 空集合（本层退化为纯 query 锚定，
    不再做在场重排，但检索仍可用）。

    这份名单是 A2 角色种子与 A3 在场判定的**共同输入**，缺变体会直接漏块：
    语料里她的说话人形态实测有 8 种（淑女格蕾丝 31 / 无名者 28 / “无名者” 11 /
    凯拉 7 / 无名者&槲寄生 1），图谱 ``alias_index`` 只覆盖其中 6 种。
    """
    raw = getattr(card, "entity_aliases", None) or {}
    names: set[str] = set()
    for canon, variants in (raw or {}).items():
        if canon:
            names.add(str(canon).strip())
        for v in variants or []:
            if v:
                names.add(str(v).strip())
    names.discard("")
    return names


class CompendiumSearcher:
    """单进程内的图 RAG 检索器（无状态，可被多角色复用）。

    ``kb`` 由 :class:`CompendiumRegistry` 懒加载后注入，构造本身不碰磁盘。
    """

    def __init__(
        self,
        kb,
        *,
        max_chunks: int = 3,
        role_weight: float = 0.3,
        graph_max_edges: int = 100,
        rerank_pool: int = 24,
    ) -> None:
        self.kb = kb
        self.retriever = kb.retriever
        self.settings = kb.settings
        self.max_chunks = max(0, int(max_chunks))
        self.role_weight = float(role_weight)
        self.graph_max_edges = max(1, int(graph_max_edges))
        self.rerank_pool = max(1, int(rerank_pool))

    # ── ① 实体链接 + ② 门控 ──
    def gate_seeds(self, query: str) -> list:
        """query → 通过门控的种子列表；空列表 = 门控关门（本层不注入）。"""
        s = self.settings
        try:
            seeds = self.retriever.link(query, top_k=s.entity_link_top)
        except Exception as exc:  # noqa: BLE001 —— 检索层异常不拖垮对话主链路
            logger.warning("图 RAG 实体链接失败，本轮跳过：%s", exc)
            return []
        if not seeds:
            return []
        entities = self.retriever.graph.entities
        kept = []
        for sd in seeds:
            ent = entities.get(sd.eid)
            if ent is None:
                continue
            etype = str(getattr(ent, "type", ""))
            if etype in GATE_ENTITY_TYPES:
                kept.append(sd)
                continue
            # 物品/概念：只有语料里够高频的专名才放行（`飞蛾` 放、`电影`/`苹果` 拦）
            if etype in GATE_OTHER_TYPES and int(getattr(ent, "mentions", 0) or 0) >= GATE_OTHER_MIN_MENTIONS:
                kept.append(sd)
        return kept

    def _role_seeds(self, role_names: set[str]) -> list:
        """角色名 → 图谱实体（每个命中名一个种子，按名去重）。"""
        if not role_names or self.role_weight <= 0:
            return []
        alias_index = self.retriever.graph.alias_index
        entities = self.retriever.graph.entities
        from compendium_rag.retriever import Seed

        out: list = []
        seen: set[str] = set()
        # 排序保证确定性：集合遍历序在 warm/cold 进程间不同（详见 retriever.link 注释）
        for name in sorted(role_names):
            eid = alias_index.get(name)
            if not eid or eid in seen:
                continue
            ent = entities.get(eid)
            # 只接受「角色」类实体：卡里的别名可能顺带写了别的东西，
            # 拿地点/概念当锚点会把无关场景拉进来。
            if str(getattr(ent, "type", "")) != "角色":
                continue
            seen.add(eid)
            out.append(Seed(eid, str(getattr(ent, "name", name)), self.role_weight, "forced"))
        return out

    # ── ③ grade：她在场吗 ──
    def grade(self, chunk, role_names: set[str]) -> int:
        """2 = 她在场（说话人命中）；1 = 仅被提及（正文含名）；0 = 无关。

        2 与 1 的区别是**口径**差别：2 才能说「我记得当时…」，1 只能说「听说…」。
        """
        if not role_names:
            return 0
        speakers = {str(x).strip() for x in (getattr(chunk, "speakers", None) or [])}
        if speakers & role_names:
            return 2
        text = str(getattr(chunk, "text", "") or "")
        if any(name in text for name in role_names):
            return 1
        return 0

    # ── ④ 切题：这一块到底是不是在讲 query 问的东西 ──
    @staticmethod
    def topical_words(seeds: list, graph) -> list[str]:
        """种子 → 可用于判定「切题」的字面词表（种子名 + 图谱别名）。

        卫生过滤是必要的：``link()`` 会把 ``77号公路`` 之外的短实体 ``77`` 也链成
        种子（type=角色，mentions 够高故未进门控），若拿它当切题词，含「77」的
        无关章节都会被判成切题。同理别名里可能混进单字（如 ``雨``）造成大面积假阳性。

        别名一并纳入是因为正文用哪种写法不确定：``无名者`` 在语料里有
        ``“无名者”`` / ``无名者&槲寄生`` / ``格蕾丝`` 等 8 种形态。
        """
        words: list[str] = []
        seen: set[str] = set()
        for sd in seeds:
            name = str(getattr(sd, "name", "") or "").strip()
            if len(name) >= 2 and not name.isdigit() and name not in seen:
                seen.add(name)
                words.append(name)
            ent = graph.entities.get(getattr(sd, "eid", ""))
            for alias in (getattr(ent, "aliases", None) or []) if ent is not None else []:
                a = str(alias or "").strip()
                if len(a) >= 2 and not a.isdigit() and a not in seen:
                    seen.add(a)
                    words.append(a)
        return words

    def topical_ids(
        self, words: list[str], channel: dict[str, float]
    ) -> tuple[list[str], dict[str, int]]:
        """切题候选集：**全语料**含词块的 chunk_id 列表（附语料序号供稳定排序）。

        为什么扫全语料而不只看 pool：77号公路 全语料 8 块提到，只有 4 块进得了
        pool/24，而全语料唯一 grade>=1 的那块（77号往事）恰在池外 —— 只看 pool
        就永远拿不到「她本人经历的 77号公路 场景」。扫描实测 6–9ms，可接受。

        **不能**把池内非切题块并进来：那样池底 grade=2 的无关块会按 grade 挤掉
        切题块，退回 F5 的失败模式。

        遍历 ``retriever.chunks``（``{chunk_id: Chunk}``）而不是 ``kb.chunks``：
        两者内容与顺序相同（``GraphRetriever.__init__`` 就是按列表序建的字典），
        但前者是检索层自己的权威视图，也让本方法不依赖 kb 的具体实现。

        **性能（2026-12-10）**：原实现每次查询都重建 ``all_chunks`` 列表与
        ``order_idx`` 字典（3695 条），并对每块跑
        ``any(w in text for w in words)``——16 个切题词时是 3695×16 ≈ 5.9 万次
        Python 层子串调用，实测 11.6 ms，占 compendium 通道的 57%。
        两处都改成与查询无关的一次性产物：

        1. ``all_chunks`` / ``order_idx`` / ``texts`` 在首次调用时算一次并缓存
           （``retriever.chunks`` 在 retriever 生命周期内不变；数据重建会换实例）。
        2. 热循环改用**定长并行列表**（``texts`` / ``chunk_ids``）+ 显式 ``break``，
           不再对每个块 ``getattr(c, "text", "")``：``getattr`` 逐块 3,695 次，
           实测 0.44 ms，且属性查找发生在**三重循环最内层**。

        ⚠️ 不要改成单条正则交替式 ``re.search("w1|w2|...")``：**实测更慢**
        （12.7 ms vs 9.3 ms）。CPython 的 ``str.__contains__`` 对 CJK 走 two-way /
        memchr 快路径，而交替式正则要为每个块尝试 N 个分支并维护回溯状态。
        这是本项目反复出现的同一类教训——「看起来能向量化」不等于更快。
        """
        if not words:
            return [], self._chunk_view()[1]
        _all_chunks, order_idx, texts, chunk_ids = self._chunk_view()
        hits: list[str] = []
        append = hits.append
        for cid, text in zip(chunk_ids, texts):
            for w in words:
                if w in text:
                    append(cid)
                    break
        if len(hits) > TOPICAL_CAP:
            hits.sort(key=lambda cid: (-channel.get(cid, 0.0), order_idx[cid]))
            hits = hits[:TOPICAL_CAP]
        return hits, order_idx

    def _chunk_view(self) -> tuple[list, dict[str, int], list[str], list[str]]:
        """``(按语料序的块列表, chunk_id→序号, 块文本, 块 id)``，只算一次并缓存。

        与 ``retriever.chunks`` 同序（``GraphRetriever.__init__`` 按列表序建字典），
        故缓存值与每次重算逐项相同。块文本与 id 单独展开成平行列表，是为了让
        热循环不再做属性查找（见 :meth:`topical_ids` 的性能说明）。
        """
        cached = self.__dict__.get("_cached_chunk_view")
        if cached is None:
            all_chunks = list(self.retriever.chunks.values())
            order_idx = {c.chunk_id: i for i, c in enumerate(all_chunks)}
            texts = [getattr(c, "text", "") or "" for c in all_chunks]
            chunk_ids = [c.chunk_id for c in all_chunks]
            cached = (all_chunks, order_idx, texts, chunk_ids)
            self.__dict__["_cached_chunk_view"] = cached
        return cached

    # ── 向量通道（可选；qvec 由 channels/compendium.py 用共享嵌入器算好）──
    def _vector_channel(self, qvec) -> dict[str, float]:
        """向量通道：``{chunk_id: cosine}``。任何失败 → ``{}``（只丢这一路）。"""
        if getattr(self.retriever, "chunk_index", None) is None:
            return {}
        vc = getattr(self.retriever, "vector_channel", None)
        if vc is None:
            return {}
        try:
            top = int(getattr(self.settings, "vector_top", 30) or 30)
            return dict(vc(qvec, top) or {})
        except Exception as exc:  # noqa: BLE001 —— 向量路永不拖垮 graph+mention
            logger.warning("图 RAG 向量通道失败，本轮跳过向量路：%s", exc)
            return {}

    # ── 词面通道（BM25 变体；不依赖实体链接/嵌入）──
    def _lex_channel(self, query: str) -> dict[str, float]:
        """词面通道：``{chunk_id: bm25}``。任何失败 → ``{}``（只丢这一路）。

        ``retriever.lex_index`` 是**首次访问才构建**的 property（5,280 块实测 2.2s），
        所以生产要在启动预热里先摸一次（`factory._warmup_compendium`），否则这 2.2s
        会落在第一句用户消息上。测试 stub 没有该属性 → 直接跳过。
        """
        if not query:
            return {}
        try:
            li = getattr(self.retriever, "lex_index", None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("图 RAG 词面索引不可用，本轮跳过词面路：%s", exc)
            return {}
        if li is None:
            return {}
        try:
            top = int(getattr(self.settings, "lex_top", 30) or 30)
            return dict(li.search(query, top) or {})
        except Exception as exc:  # noqa: BLE001
            logger.warning("图 RAG 词面通道失败，本轮跳过词面路：%s", exc)
            return {}

    @staticmethod
    def _rrf_weights(s, has_vector: bool, has_lex: bool = False) -> dict[str, float]:
        """RRF 通道权重。缺字段（测试 stub）时退回 1.0 = 历史行为。

        adapter 专用的 ``adapter_vector_weight``（若设了）优先于共享的
        ``vector_weight`` —— 后者是 `KnowledgeBase.retrieve` / 评估脚本的冻结口径，
        改它会让别人的评测静默漂移。
        """
        w = {"graph": float(getattr(s, "graph_weight", 1.0)), "mention": 1.0}
        if has_vector:
            vw = getattr(s, "adapter_vector_weight", None)
            if vw is None:
                vw = getattr(s, "vector_weight", 1.0)
            w["vector"] = float(vw)
        if has_lex:
            lw = getattr(s, "adapter_lex_weight", None)
            if lw is None:
                lw = getattr(s, "lex_weight", 0.0)
            w["lex"] = float(lw)
        return w

    @staticmethod
    def _rrf_k(s) -> int:
        """RRF 的 k：adapter 专用值优先，否则回退共享 ``rrf_k``（默认 60）。"""
        k = getattr(s, "adapter_rrf_k", None)
        if k is None:
            k = getattr(s, "rrf_k", 60)
        return int(k)

    # ── 检索入口 ──
    def retrieve(
        self,
        query: str,
        role_names: set[str] | None = None,
        qvec: list[float] | None = None,
    ) -> list[RetrievedChunk]:
        """query → list[RetrievedChunk]（空列表 = 门控关门 / 零命中）。

        ``qvec``：query 的查询向量，由 `channels/compendium.py` 用 roleplay 共享
        嵌入器算好后传入。**None = 与改造前逐位一致**（不走向量、不花一次嵌入）。
        给了 qvec 且有 ``chunk_index`` → 追加 ``"vector"`` 通道进 RRF。

        2026-12-21 的数学修正（339 条实测，gold 命中 top3）：
        旧实现 `rrf_fuse` 的融合分**算完就丢**，最终排序的次级键是
        `channel[cid] = max(graph/mention 原始分)` —— PPR 原始分 ~1.87、
        mention ~0.9–1.0、cosine ~0.5，三个量纲不可比，多通道共识被作废。
        现在次级键统一用 **RRF 融合分**（`fused_scores`）：即便不开向量，
        也从 43/338 (12.7%) 提到 68/338 (20.1%)；再开向量（w_vec=3）→ 206/338 (61.0%)。
        `topical_ids` 的 400 上限截断同样改用融合分排序（不然那一刀仍按 raw 量纲砍）。
        """
        if not self.max_chunks:
            return []
        role_names = role_names or set()
        seeds = self.gate_seeds(query)
        if not seeds:
            return []
        merged = [*seeds, *self._role_seeds(role_names)]
        s = self.settings
        try:
            graph_scores, _edges = self.retriever.graph_channel(
                merged,
                damping=s.ppr_damping,
                max_iter=min(int(s.ppr_max_iter), PPR_MAX_ITER),
                max_edges=self.graph_max_edges,
            )
            channels = {
                "graph": graph_scores,
                "mention": self.retriever.mention_channel(merged),
            }
            if qvec is not None:
                vscores = self._vector_channel(qvec)
                if vscores:
                    channels["vector"] = vscores
            # 词面通道：权重为 0（默认）时**根本不加进 channels** —— 加进去会以
            # w=0 的分数进入融合池，把纯 lex 命中块塞成 0 分候选，改变旧行为。
            if float(self._rrf_weights(s, False, True).get("lex", 0.0)) > 0.0:
                lex_scores = self._lex_channel(query)
                if lex_scores:
                    channels["lex"] = lex_scores
            fused = self.retriever.rrf_fuse(
                channels,
                k=self._rrf_k(s),
                weights=self._rrf_weights(s, "vector" in channels, "lex" in channels),
                top_n=max(self.rerank_pool, self.max_chunks),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("图 RAG 融合失败，本轮跳过：%s", exc)
            return []
        if not fused:
            return []

        # ⑤ 两级重排：先切题，再在场
        pool = list(fused)[: self.rerank_pool]
        pool_ids = [ev.chunk_id for ev in pool]
        fused_scores: dict[str, float] = {}
        for ev in fused:
            fused_scores[ev.chunk_id] = float(ev.score)
        channel: dict[str, float] = {}
        for src in channels.values():
            for cid, sc in src.items():
                if sc > channel.get(cid, 0.0):
                    channel[cid] = sc

        words = self.topical_words(seeds, self.retriever.graph)
        # 400 上限截断按融合分排序（原先按 channel raw：量纲不可比）
        topical, order_idx = self.topical_ids(words, fused_scores)
        # 切题集为空 → 拿不到任何原文依据，退回全池（由块头「你不在场，只能听来」兜住）
        candidates = topical or pool_ids
        if not candidates:
            return []

        grades = {
            cid: self.grade(self.retriever.chunks.get(cid), role_names)
            for cid in candidates
        }
        # 主键 grade（在场优先），次级键 RRF 融合分（多通道共识），三级键语料序号（确定性）。
        # 次级键不能省：切题候选可能几百块，池外候选的融合分为 0 会让排序退化为语料顺序。
        ranked = sorted(
            candidates,
            key=lambda cid: (-grades[cid], -fused_scores.get(cid, 0.0), order_idx.get(cid, 0)),
        )[: self.max_chunks]
        head = [cid for cid in ranked if self.retriever.chunks.get(cid) is not None]
        if not head:
            return []

        # ⑥ 分数重映射 + 转 RetrievedChunk
        #
        # 分数写**名次**而不是 raw：重排已经**故意**推翻了 RRF 原始次序（grade 优先），
        # 若分数仍忠实反映 raw，`persona_prompt._filter_chunks` 末尾的
        # `sort(key=score, reverse=True)` 会把这个重排又翻回去 —— 在场块被挤到后面。
        # 名次映射严格单调递减（步长 0.4/n），既保证重排不被撤销，又稳稳落在
        # 0.6–1.0 带内（远超 MIN_CONTEXT_SCORE=0.05，与 plot_graph 同口径）。
        # raw 原值保留在 metadata["cmprag_score"] 里，便于排查/回归。
        n = len(head)
        out: list[RetrievedChunk] = []
        for i, cid in enumerate(head):
            chunk = self.retriever.chunks.get(cid)
            text = str(getattr(chunk, "text", "") or "").strip()
            if not text:
                continue
            score = round(SCORE_BASE + SCORE_SPAN * (n - i) / n, 4)
            out.append(
                RetrievedChunk(
                    text=text,
                    score=score,
                    metadata={
                        "namespace": "cmprag",
                        "via": "cmprag",
                        "source_type": "cmprag_scene",
                        "speakers": list(getattr(chunk, "speakers", None) or []),
                        "chapter_title": str(getattr(chunk, "chapter_title", "") or ""),
                        "scene_title": str(getattr(chunk, "scene_title", "") or ""),
                        "section": str(getattr(chunk, "chapter_title", "") or ""),
                        "grade": grades.get(cid, 0),
                        "cmprag_score": round(float(channel.get(cid, 0.0)), 6),
                        "rrf_score": round(float(fused_scores.get(cid, 0.0)), 6),
                    },
                )
            )
        return out


def _load_settings(directory: str):
    """roleplay 配置目录 → compendium_rag Settings（不改 compendium 任何默认值）。"""
    from compendium_rag.config import get_settings

    base = get_settings()
    if not directory:
        return base
    path = Path(directory)
    if path == base.data_dir:
        return base
    return base.with_(data_dir=path)


class CompendiumRegistry:
    """图 RAG 检索器注册表：**进程级懒加载**（一次加载 ~11.5 MB 图 + 24 MB npz）。

    加载失败（数据缺失 / numpy 缺失 / 图谱 build 未跑）→ ``get()`` 返回 None，
    编排器退回空列表，与开关关闭的表现一致。
    """

    def __init__(
        self,
        directory: str = "./data/compendium_rag",
        *,
        max_chunks: int = 3,
        role_weight: float = 0.3,
        graph_max_edges: int = 100,
        rerank_pool: int = 24,
        embedder=None,
    ) -> None:
        self._dir = directory
        #: roleplay 的共享嵌入器（`build_embedder` 的进程级单例）。向量通道的 qvec 由
        #: `channels/compendium.py` 用它算（TTL 缓存 + 单飞已跨通道复用）。
        #: None → 向量路自动关闭（仍然 graph+mention 正常）。
        self.embedder = embedder
        self._cfg = dict(
            max_chunks=max_chunks,
            role_weight=role_weight,
            graph_max_edges=graph_max_edges,
            rerank_pool=rerank_pool,
        )
        self._searcher: CompendiumSearcher | None = None
        self._failed = False

    def get(self) -> CompendiumSearcher | None:
        if self._searcher is not None:
            return self._searcher
        if self._failed:
            return None
        try:
            from compendium_rag.pipeline import load_kb

            kb = load_kb(_load_settings(self._dir))
        except Exception as exc:  # noqa: BLE001 —— 缺数据/缺依赖都只是降级
            self._failed = True
            logger.warning("图 RAG 知识库加载失败，本层停用：%s", exc)
            return None
        self._searcher = CompendiumSearcher(kb, **self._cfg)
        return self._searcher

    def peek(self) -> dict:
        """状态探查（调试 API 用）：是否已加载 / 是否失败 / 数据目录。"""
        return {
            "loaded": self._searcher is not None,
            "failed": self._failed,
            "directory": self._dir,
            "embedder": getattr(self.embedder, "name", None),
            **self._cfg,
        }
