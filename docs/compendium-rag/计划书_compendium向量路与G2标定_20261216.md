# compendium 生产通路补向量路 · G2 阈值标定 · 文档回写 —— 方案（**W2 已于 2026-12-21 实施；2026-12-22 又加 lex**）

> 编写时间：2026-12-16
> 状态：**W2（接向量通道）已实施，2026-12-21**；**2026-12-22 追加词面 lex 通道**；W1/W3/W4/W5 未做。
> 实施记录 + 实测见 `../refactor-2026/RAG数学审查_向量通道上线_20261221.md`
> 与 `../refactor-2026/RAG数学审查_lex通道与grade证伪_20261222.md`。
> 实施要点：`retrieve(q, role_names, qvec=None)` + `CompendiumRegistry(embedder=…)` +
> `channels/compendium.py::_query_vector`（四道闸）+ `CMPRAG_ADAPTER_VECTOR_ENABLED/VECTOR_TOP/VECTOR_WEIGHT`；
> **同时把最终排序的次级键从「通道 raw 分」改成「RRF 融合分」**（本方案 §2-2 没预见到：这是最大杠杆）。
> 2026-12-22：词面 lex 通道也接进适配层（`CMPRAG_ADAPTER_LEX_WEIGHT=4.0` + `CMPRAG_ADAPTER_RRF_K=1`，
> 与共享 `CMPRAG_LEX_WEIGHT`/`CMPRAG_RRF_K` 分开，不动评估冻结口径）；**grade 在场重排被证伪**（Q4 的「另开任务」不要做）。
> 实测 339 条（gold 命中 top3，非官方口径）：改前 43/338 → 无向量+RRF 排序 68 → +向量(w=3) 206 → **+lex(k=1,w=4) 303**。
> 原方案正文以下不改，作为当时的判断留档。
>
> 目标读者：下一轮执行者（自包含，不需要翻对话）
> 文中每个数字都是 2026-12-16 在本机实测/实读的，注明了来源文件或命令；不是估算。
> 相关文档：`architecture.md`（§4 四缺口已修记录）、`../refactor-2026/图RAG-vs-向量RAG-实测结论_2026-11-15.md`（主证据）、`计划书_增量补充新剧情_20261214.md`（阻塞项）。

---

## 0. 这份方案解决什么

上一轮想“借外部设计思路补强 RAG”，实际排查后发现两条线索：

1. **四缺口 G1–G4 已经在 2026-10-22 修完并提交**（`d5fe570`），只剩文档状态没回写。不是待办。
2. **真正没做的是**：`docs/refactor-2026/图RAG-vs-向量RAG-实测结论_2026-11-15.md` 的第一条建议——**compendium 生产通路只有 graph + mention 两路，没有向量路**，而 `chunk_index.npz` 建了却从未被调用；外加 G2 的 `vector_min_score` 阈值从未标定。

本方案把这件事拆成可执行、可验收、可回滚的工作包，**并修正 11-15 那份实测里与生产口径不一致的三个地方**（见 §3）。所有代码改动都排在拍板之后。

---

## 1. 现状基线（2026-12-16 实读）

### 1.1 生产检索链路（`CompendiumSearcher.retrieve`，`src/roleplay/core/knowledge/compendium_adapter.py:290`）

```
query
 └─ gate_seeds(query)            :132  实体链接 + 白名单门控
     ├─ 零种子 → return []      :296-297  ★ 门控关门，后面全不走
     └─ merged = seeds + _role_seeds(role_names)   :298
 └─ graph_channel(merged)        :300  PPR（迭代上限 min(settings.ppr_max_iter, PPR_MAX_ITER=15) :76,:304）
 └─ mention_channel(merged)      :309
 └─ channels = {"graph": …, "mention": …}   :307-310   ★ 没有 "vector"
 └─ rrf_fuse(channels, k=s.rrf_k, top_n=max(rerank_pool, max_chunks))   :311-315
     ★ 没有传 weights
 └─ pool = fused[:rerank_pool]   :323
 └─ channel[cid] = max(通道分)   :326  ★ 只遍历 channels["graph"] 与 channels["mention"]
 └─ topical_ids(words, channel)  :332  全语料子串匹配（含种子名/别名）→ candidates = topical or pool_ids  :334
 └─ sorted(candidates, key=(-grade, -channel.get, order))[:max_chunks]   :344-347
 └─ 分数重映射 0.6–1.0 + 转 RetrievedChunk   :367-385
```

关键事实：

| 事实 | 证据 |
|---|---|
| 生产通路 `channels` 只有 `graph` + `mention`，无 `vector` | `compendium_adapter.py:307-310`；全 `src/roleplay` 搜 `qvec|vector_channel|chunk_index` 只命中 `plot_graph.py`，compendium 一处没有 |
| `src/compendium_rag/retriever.py` 的向量通道本身已经写好，且有 G2 `min_score` | `retriever.py:1138 vector_channel`、`:1244 if qvec is not None: channels["vector"]=…`、`:1151 rrf_fuse(weights=…)` |
| `ChunkIndex.search` 的 `min_score` 默认 `None`（关闭），过滤在截断前 | `retriever.py:132-170`；`config.py:173-174`；`architecture.md §4.2` |
| `rrf_fuse` 默认各通道权重都是 1.0，可传 `weights` | `retriever.py:1151-1178`：`w = weights.get(ch, 1.0)` |
| compendium 侧已有 `vector_weight` / `graph_weight`（`CMPRAG_VECTOR_WEIGHT` / `CMPRAG_GRAPH_WEIGHT`，默认 1.0）且 `KnowledgeBase.retrieve` 会传 | `config.py:178-181`；`pipeline.py:418-419` —— **但 roleplay 走的是 `CompendiumSearcher.retrieve`，不走 `KnowledgeBase.retrieve`，所以这两个权重目前对生产无效** |

### 1.2 运行配置（本机 `.env` 实读）

- `.env` 里 **没有任何 `CMPRAG_*` 键**（`Select-String -Path .env -Pattern CMPRAG` 只命中 3 行注释）。因此 `compendium_rag.config.get_settings()` 全部走代码默认：
  - `rrf_k = 60`（`config.py:200`）
  - `lex_weight = 0.0`（`config.py:188-189`）→ **生产没有词面通道**
  - `vector_weight = graph_weight = 1.0`（未使用，见上）
  - `retrieval_pool_top_n = None`、`retrieval_vector_min_score = None`（`config.py:166-174`）
- 文档常说的“生产配置 `CMPRAG_LEX_WEIGHT=1.0 / CMPRAG_RRF_K=1`”**只存在于评测脚本里**（`scripts/audit_common.py:54-55` 等显式 set），生产进程没有设。若将来把这两个值写进 `.env`，会同时改变线上行为——这把“评测口径”与“线上口径”分成了两套，属于需要拍板的决策（§6-Q5）。

### 1.3 数据工件：**当前处于“增量新剧情做到一半”的状态**（阻塞项）

| 工件 | 当前值 | 时间 | 说明 |
|---|---|---|---|
| `data/compendium_rag/corpus.json` | 221 章 | 2026-12-14 16:11 | 已合并（旧 151 + 新 70） |
| `data/compendium_rag/chunks.json` | 5,280 块 | 2026-12-14 16:11 | 旧 3,695 块文本**逐字未变**（含标题前缀的嵌入文本也 3695/3695 相同）；新增 1,585 块 |
| `data/compendium_rag/graph.json` | 7,033 实体 / 27,110 边，指纹 `14daf1bbfa407388`，normalizer `n2` | **2026-10-10 09:46** | ★ 旧的，只含 151 章 |
| `data/compendium_rag/chunk_index.npz` | 3,695 × 1024（float32，已 L2 归一化） | **2026-09-27 17:52** | ★ 旧的；id 覆盖 3695/5280（**69.98%**），缺 1,585 块的向量 |
| `data/compendium_rag/entity_index.npz` | 7,033 行 | 2026-09-27 17:54 | ★ 旧的，与新实体不对应 |
| 抽取缓存 | `cn:kimi-k2.6` 名下 3,734 / 5,280 命中（缺 1,546） | — | 2026-12-16 实跑 `ExtractionCache.get_raw(cache_key(…))` |

> **结论：向量路这件事必须排在“增量新剧情”完成之后**。`计划书_增量补充新剧情_20261214.md` 的步骤 3–6 没跑完：只补了 corpus/chunks，`graph.json` 与两个索引还是 10 月/9 月的。
> 在那之前接向量路：索引只覆盖 70% 块，图里没有新章节的实体种子（门控仍是旧的），任何 339/300 评测读数都不可比（该计划 §7.3 明说过“改语料 = 换数据集，旧读数一律不能直接比”）。
> 另外，因旧 3,695 块的嵌入文本没有任何变化，**重建 `chunk_index.npz` 可以只嵌 1,585 个新块**（旧 3,695 行原样保留），不必重嵌 5,280 条；但 `build_indexes()`（`pipeline.py:312-341`）目前是全量重嵌，执行者可以另写增量脚本或接受全量。`entity_index.npz` 必须全量重建（实体变了）。

### 1.4 一个被忽略的数据事实：在场重排当前是**失效的**

- `roleplay/core/knowledge/compendium_adapter.py:85 role_names_from_card(card)` 读 `card.entity_aliases`；
- `data/characters/wu_ming_zhe.json` 的 `"entity_aliases": null`（git HEAD 也是 null，`data/characters/_active.json` 指向 `wu_ming_zhe`）；
- ⇒ `role_names = set()` ⇒ `_role_seeds` 返回 []（`:157-180`），`grade()` 全部返回 0（`:182-197`）；
- ⇒ `ranked` 的排序键 `(-grade, -channel, order)` 里第一项恒为 0，**“两级重排：先切题、再在场”退化成“只按通道分”**。
- 这不阻塞向量路，但它意味着：**任何“按生产完整路径复测”的脚本，如果拿真实角色卡，都会复现这个退化**；反过来，若想真正评估重排的价值，得先修这张卡的别名（是数据修复，另立项，见 §6-Q4）。

---

## 2. 11-15 实测的回溯：它给出的数字能用吗

证据提交 `7148b94`（2026-11-15）新增了 3 个脚本 + 2 个 JSON + 1 份文档；**这三个脚本目前在工作树里是删除状态**（`git status` 显示 ` D scripts/eval_compendium_prod_ab.py` 等），可从 `git show 7148b94:scripts/…` 取回。`data/knowledge/_audit/compendium_prod_ab_339.json`（696 B）只有 4 个配置的汇总：

| 配置 | n | R@1 | R@3 | MRR | 空返回 | P50 |
|---|---|---|---|---|---|---|
| prod（图+提及） | 339 | 0.236 | 0.4454 | 0.340 | 2.95% | 983.1 ms |
| with_vec（图+提及+向量） | 339 | 0.413 | 0.6313 | 0.537 | 2.95% | 977.0 ms |
| graph_only | 339 | 0.236 | 0.4454 | 0.340 | 2.95% | 980.1 ms |
| vec_only | 339 | 0.6106 | 0.7522 | 0.6864 | 2.95% | **6.9 ms** |

提交信息里还有一句（**文档与 JSON 都没落**）：40 条小样本权重扫描 `graph:vector = 0.5:1` 最优 0.750，等权 0.725，2:1 掉到 0.600。

**三个与生产口径不一致的地方（必须修正，否则照搬会误判）：**

1. **PPR 迭代上限不同**：脚本写 `max_iter=min(cfg.ppr_max_iter, 76)`（=50），生产是 `min(settings.ppr_max_iter, PPR_MAX_ITER=15)`（`compendium_adapter.py:76,304`）。迭代 15 与 50 的历史实测 top-3 在 12 条查询上一致，但那是旧图旧块；必须按 15 重测。
2. **脚本没跑生产的两级重排**：脚本只做 `rrf_fuse → fused[:top_k]` 并按“答案是否出现在块文本”打分（`top_k` 默认 5）。生产在 RRF 之后还有 `topical`（全语料含种子名的候选集）→ `grade` → `max_chunks=3` 的排序截断（`:322-350`）。**向量要把收益带进最终 3 块，必须穿过这两层。**
   - 特别是 `topical` 是一道**字面硬过滤**：`candidates = topical or pool_ids`，而 `topical` = 全语料中含种子名/别名的块（上限 400）。向量 top-30 里不含种子名的块，**在现生产结构下根本进不了候选**。
   - 更隐蔽：`channel` 字典目前只由 graph/mention 构成（`:326`），池外 topical 候选的通道分是 0，排序退化为语料顺序（代码注释自己也写了）。接向量时必须把 vector 分并进这个 `channel` 字典，否则向量对排序零作用。
3. **`vec_only` 也过了门控**：脚本先 `seeds = searcher.gate_seeds(q)`，`if not seeds: items=[]` 对所有 mode 一样。所以 0.752 是“**门控内的向量**”，不是“无门控的向量”。无种子查询要不要也走向量，是一个独立决策（§6-Q2），不能把 0.752 当它的上界。

还有两条使用限制：

- 339 集是 9 月 26 日基于 **3,695 块 / 151 章**标的（`data/eval_set_i/annotated.jsonl`，339 行；`_pool` 分布 T1 185 / U 110 / MULTI 44）。语料扩到 5,280 块后就是新数据集，**旧读数不能直接当验收基线**。
- 权重扫描只有 40 条、无落盘产物，不能当决策依据；必须用全 339 条重扫并保留 JSON。

---

## 3. 工作包（按依赖顺序）

> 原则沿用 `architecture.md §8 改动守则`：新旋钮默认关闭复现旧行为；排序确定化；收益在真实工件上量；不把正确性修复包装成召回提升。
> 命名约定：`W0` 是前置阻塞，`W1–W5` 是本次建议范围。

### W0（前置，不属于本方案执行，但必须等）：完成增量新剧情

按 `计划书_增量补充新剧情_20261214.md` §5 步骤 0–8 执行完（抽 1,546 块 → 构图 → 重建两个索引 → 测试）。**完成的判据**（原文 §5 步骤 5/6）：

- `graph.json` mtime 是执行日，`entities > 7033`、`edges > 27110`、fingerprint 变了；
- `chunk_index.npz` = 5,280 行，`entity_index.npz` = 新图实体数；
- `pytest tests/compendium_rag` 0 failed。

**在这之前本方案 W2–W4 一律不动**（可先做 W1 的 harness 恢复与口径修正、W5 的文档回写）。

### W1：恢复并校准 339 评测 harness（只读，零产品改动）

目标：得到一条“走生产完整 `CompendiumSearcher.retrieve`”的评测路径，产出可与生产对话对照的基线 JSON。

1. 从 `7148b94` 取回三个脚本到 `scripts/`（或重写一个更小的 `scripts/eval_compendium_fullpath.py`）：
   ```powershell
   git show 7148b94:scripts/eval_compendium_prod_ab.py   > scripts/eval_compendium_prod_ab.py
   git show 7148b94:scripts/eval_compendium_ablation.py  > scripts/eval_compendium_ablation.py
   git show 7148b94:scripts/eval_channels_ab.py          > scripts/eval_channels_ab.py
   ```
2. 新增/改造一个 `fullpath` 模式：直接调用 `searcher.retrieve(q, role_names=set())`（真实生产函数，`max_chunks=3`、`PPR_MAX_ITER=15`、`topical`/`grade` 排序全在），对返回的 `RetrievedChunk.text` 判答案命中，**同时**保留旧的 `fused[:top_k]` 口径并排报告（两个口径不混）。
3. 修正 §2 的三处口径差：`max_iter` 用 `PPR_MAX_ITER`（15）；报告里带上实际生效的配置快照（`rrf_k`, `lex_weight`, `ppr_max_iter`, `max_chunks`, `rerank_pool`, `graph_max_edges`, `vector_min_score`, `pool_top_n`，可照 `scripts/audit_common.py new_report()` 的格式）；记录所用 `graph.json` 指纹/边数、`chunk_index.npz` mtime 与行数（`architecture.md §8.5` 的“动数据前先量爆炸半径”）。
4. **阳性对照**（11-15 文档 §5 踩过的三个坑，任何新脚本必须自带）：
   - 确认 `searcher.retriever.chunk_index.size == len(chunks)`；
   - 确认 qvec 真的非空且维数 = 1024（维度不符 `matrix @ q` 会抛，别吞异常）；
   - 用一个已知能命中的题（如“哑谜的姐姐…命名方案”→ 霍夫曼结）验证向量分出现在 `Evidence.channels["vector"]`。
5. 产出：`data/knowledge/_audit/compendium_fullpath_baseline_<date>.json`（4 模式 × 2 口径 × n=339）与一句结论。

**注意**：qvec 用 `compendium_rag.embedder.OllamaEmbedder`（它是 async context manager，必须 `async with`；批量嵌一次，不要逐条 `asyncio.run`），模型必须与 `chunk_index.npz` 建索引时同源（`CMPRAG_EMBED_MODEL`，当前 bge-m3 / 1024）。脚本里这些坑 11-15 文档 §5 已逐条记过。

### W2：给 `CompendiumSearcher` 接上向量通道（默认关闭）

改动面（都是 `src/roleplay/core/knowledge/compendium_adapter.py`，不改 `src/compendium_rag` 算法）：

| 点 | 现状 | 改法 |
|---|---|---|
| 签名 `retrieve(self, query, role_names=None)` :290 | 无 qvec | 加可选 `qvec: list[float] | None = None`（位置参数兼容，默认 None = 旧行为逐位一致） |
| `channels = {graph, mention}` :307 | 无 vector | `if qvec is not None and self.retriever.chunk_index is not None: channels["vector"] = self.retriever.vector_channel(qvec, vector_top)` |
| `rrf_fuse(...)` :311 | 不传 weights | 传 `weights={"graph": s.graph_weight, "mention": 1.0, "vector": s.vector_weight}`（三个默认都是 1.0 ⇒ 与不传逐位等价；这就是权重旋钮，不必新增字段） |
| `channel` 字典 :326 | 只遍历 graph/mention | 改成遍历 `channels.values()`（或显式加 `vector`），否则向量对第二轮排序无贡献（§2-2） |
| `topical` 词表 :331 | 仅 `topical_words(seeds, graph)` | **不动**（决策点 §6-Q3：是否允许向量块绕过 topical 需单独评估，默认不动） |
| 失败路径 | — | 向量调用包在已有的那层 `try/except` 里；`chunk_index is None`/qvec None/异常 → 跳过 vector，graph+mention 照常（零回归） |

**qvec 从哪来（生产）**——推荐复用 roleplay 已有的共享嵌入器，不新建：

- `build_embedder(s)` 进程级 memoize（`src/roleplay/core/knowledge/embedder.py:432`，`_EMBEDDER_CACHE`；提交 `dd77190` 的成果），`KnowledgeBase._emb` 就是它（`factory.py:64-67`）；`build_plot_registry` 也在复用（`factory.py:401`）。
- 在 `CompendiumChannel._retrieve`（`src/roleplay/core/knowledge/channels/compendium.py:40-49`）里，**先**异步算 qvec（`await emb.aembed_query(ctx.query)`，带 TTL 缓存 + 单飞，`embedder.py:318` 起），**再** `asyncio.to_thread(searcher.retrieve, ctx.query, role_names, qvec=qvec)`。
- 传入方式：`CompendiumRegistry` 构造时接 `embedder=`（`factory.py:116-122` 一带把 `kb._emb` 传进去，和 `build_graph_registry(… embedder=kb._emb)` 同一模式，`factory.py:442`）；`CompendiumChannel` 从 registry 取。
- **模型/维度护栏**：`kb._emb.name` 与 `compendium_rag` 的 `embed_model`、`chunk_index.matrix.shape[1]` 三者必须一致（当前 `.env`：`ROLEPLAY_EMBED_MODEL=bge-m3`，`.env:58`；compendium 默认 `bge-m3`/1024）。不一致或嵌入失败 → **跳过向量路**（不抛、不降级整条通道）。注意 `OllamaEmbedder._prefixed` 只对模型名含 `nomic` 的加 `search_query:` 前缀（`embedder.py:280-284`），**bge-m3 不加前缀，与 `build_indexes` 的文本侧嵌入口径一致**（`pipeline.py:323-324` 的文档侧前缀是 “章节名｜场景名\n正文”，那已烘进索引；查询侧 11-15 脚本也是纯 query 无前缀）。
- **不要**在 adapter 里新建第二个 `compendium_rag.embedder.OllamaEmbedder` 每查询一个 `async with`：会多一次 HTTP 往返且享受不到 lore/plot 已共享的 TTL 缓存（`dd77190` 专门修过重复嵌入）。

**配置入口**（不新增 roleplay `Settings` 字段，避免动 `tests/test_settings_namespaces.py:125 EXPECTED_FIELD_COUNT = 224` 的守卫）：

- 权重：reuse `CMPRAG_GRAPH_WEIGHT` / `CMPRAG_VECTOR_WEIGHT`（`config.py:178-181`，已有）；
- `vector_top`：目前是 AB 脚本字面量 30；生产需要固定值，建议加 `CMPRAG_VECTOR_TOP`（`compendium_rag` 的 `Settings` 新增一个字段不影响 roleplay 字段计数守卫），默认 30（与 `retrieve(vector_top=30)` 一致）；
- 开关：建议加 `CMPRAG_ADAPTER_VECTOR_ENABLED`（默认 False）或复用 `CMPRAG_VECTOR_WEIGHT=0.0` 作为关（两者语义不同：关是“不走向量、不花嵌入”，权重 0 是“走了但 RRF 权重 0”——仍需嵌一次，选择显式开关更清楚）。

**测试**（`tests/test_compendium_adapter.py`，现有 13 个 `def test_`（参数化收集为 14 条）stub 测试，`_Retriever` stub 无 `vector_channel`，`_Settings` 仅 4 字段）：
- 默认 `qvec=None` 时 `retrieve` 返回与现在**逐元素相等**（旧 stub 无 `vector_channel`，走 `qvec is None` 分支不碰它）；
- 传 qvec 且 stub 有 `vector_channel` 时：`rrf_fuse` 收到了 `"vector"` key、`channel` 字典包含向量分、`weights` 被传入（stub 捕获参数断言）；
- `chunk_index is None` 或 `vector_channel` 抛异常 → 结果与 qvec=None 相同（降级不抛）；
- 权重默认 1.0 时结果 == 不传 weights 时结果（等价性锁定）；
- `vector_min_score` 透传（若做 W4）。

### W3：扫 `graph : vector` 权重比（全 339、走生产全路径）

- 变量：`CMPRAG_GRAPH_WEIGHT ∈ {0, 0.25, 0.5, 0.75, 1.0}` × `CMPRAG_VECTOR_WEIGHT ∈ {0.5, 1.0, 1.5, 2.0}`（可加 `rrf_k ∈ {1, 60}` 两档——生产是 60，别混）；
- 每一档都过 W1 的 fullpath 口径（生产 rerank 之后），报告 `hit@3 / MRR / 空返回 / p50 / 平均注入块数`，并报 `n_improved / n_regressed`（逐题翻转表要落盘）；
- 选档规则（沿用本项目口径纪律）：**先看 hit@3 不退化，再看 MRR，再挑最紧（最小图权）的档**；不要用单题/40 条小样本定档；
- 产出：`data/knowledge/_audit/compendium_vector_weight_sweep_<date>.json` + 一段结论；
- 只有扫描结果 + 用户点头，才允许把默认改成非 1.0 的权重。

### W4：G2 向量相似度下限标定（可选，依赖 W2/W3）

- 代码已就绪：`ChunkIndex.search(..., min_score)` 过滤在截断前（`retriever.py:132-170`）、`Settings.retrieval_vector_min_score` 默认 `None`（`config.py:173-174`）、`compendium_adapter` 需把 `vector_min_score` 传进 `vector_channel`（W2 顺手，或单独加一个 `CMPRAG_RETRIEVAL_VECTOR_MIN_SCORE` 透传）。
- 标定流程（`architecture.md §4.2` 已写，**从未执行**）：
  - 旧分布（3695 块、bge-m3 中文）来自 `data/compendium_rag/reports/rank_collect_k1c300_top30.json`：n=4578，min 0.3178 / p10 0.4247 / p25 0.4558 / median 0.4973 / p75 0.5357 / max 0.6571；**BGE 模型卡的 [0.6,1] 不适用，套 0.6 会砍掉约一半证据**；
  - 语料换成 5280 块后**这份分布也旧了**——需用新 `chunk_index.npz` + W1 harness 重新采集 qvec 相似度分布（同样的 `rank_collect` 口径），再在 `{0.40, 0.42, 0.4247, 0.45, 0.47, 0.50}` 上扫 fullpath 的 hit@3/MRR/平均证据数；
  - 选 **hit@3 不退化的最紧值**；写进 `docs/compendium-rag/` 决策记录后才允许把默认从 `None` 改掉；
  - 重要反例（已记录）：LightRAG 引入 cosine threshold 后因“全空”又移除——所以先保持 `None` 默认，标定只是提供候选值。
- 产出：`data/compendium_rag/reports/vector_min_score_sweep_<date>.json` + 决策条。

### W5：文档状态回写（零风险，可先做）

四处旧状态与事实不符（均为 2026-12-16 实读）：

| 位置 | 现在写的 | 应改为 |
|---|---|---|
| `docs/README.md:44` | `**已定稿、未实施**` | 已实施（`d5fe570`，2026-10-22），附一句“G2 阈值仍为 None” |
| `docs/compendium-rag/检索四缺口修复计划_v10_2026-10-21.md:3` | `状态：**已定稿、未实施**` | `状态：**已实施**（d5fe570；G2 标定未做，见 §4.2 的“当前保持 None”）`；同文 §4.2 的“标定流程”保留为未办事项 |
| `docs/compendium-rag/CHRONICLE.md` | 搜 `四缺口|G1|G2|G3|G4|d5fe570` **0 命中** | 补一条 2026-10-22 的历史条目（来源 `d5fe570` + `four_gaps_change_report_2026-10-21.{json,md}`） |
| `docs/README.md` 的 `compendium-rag/（13 份）` 计数与列表 | 不含 12-14 的 `计划书_增量补充新剧情_20261214.md`（untracked） | 补一行并改计数 |

另外两处“状态是真实但易误导”的，不改文件、本次在方案里标注即可：

- `architecture.md §4` 写“四条全部修复 ✅”属实，但 §4.2 末尾“标定流程未执行、当前保持 None”同样要保留——不要因为“全部修复”就以为 G2 阈值开了；
- `docs/compendium-rag/architecture.md §6` 还写着 `chunks 3695 / graph 27110` 等 10-21 的数字，等 W0 跑完一并更新。

---

## 4. 验收标准（硬性）

1. `pytest tests/test_compendium_adapter.py`、`pytest tests/compendium_rag/` 全绿；`scripts/check_layers.py` 违规 0 增量。
2. **默认关闭路径逐位等价**：`qvec=None` 或开关关 → `retrieve()` 返回的 `RetrievedChunk` 列表（text/score/metadata）与改动前逐元素相同（用现有 13 个 stub 测试 + 一个新的“快照对照”测试锁住）。
3. 开启路径：W1 的 fullpath 339 条上，**hit@3 相对“同一天的 prod 基线”不退化**，MRR 不退化，平均注入块数不增加（`max_chunks=3` 不变 → 仍 ≤3）；`p50` 增量 ≤ 1 次嵌入往返（复用共享 embedder 时热态 ~0，冷态实测参考 137.7 ms，`dd77190`）。
4. 权重/阈值只能按 W3/W4 的扫描结果定档，且报告必须带 config 快照 + 图指纹 + 索引行数；禁止用 40 条小样本或旧的 3695 块读数当依据。
5. 不得宣称“召回提升”：W2/W3 的读数只对 339 集某个时点的语料有效；语料已从 151→221 章，旧 300/盲测/CBI 读数全部不可比（`计划书_增量补充新剧情` §7.3）。

**回滚**：所有改动都在 `compendium_adapter.py` + `channels/compendium.py` + `factory.py` 的装配处 + （可选）`compendium_rag/config.py` 一个字段，单一 commit；`git revert` 即回。运行时回滚：把开关 env 设 0 即回到 graph+mention。

---

## 5. 复现命令（给执行者）

```powershell
# 0) 看当前是不是“增量做到一半”的状态
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH='src'
.\.venv\Scripts\python.exe -c @"
import sys; sys.path.insert(0,'src')
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import ExtractionCache, cache_key, PROMPT_VERSION
s=get_settings(); ch=P.load_chunks(s); c=ExtractionCache(s.cache_dir)
hit=sum(1 for x in ch if c.get_raw(cache_key(x,s.llm_model,PROMPT_VERSION)) is not None)
print('chunks', len(ch), 'cache_hit', hit, 'miss', len(ch)-hit, 'rrf_k', s.rrf_k, 'lex_weight', s.lex_weight)
"@

# 1) 取回被删除的 339 评测脚本
git show 7148b94:scripts/eval_compendium_prod_ab.py > scripts/eval_compendium_prod_ab.py
git show 7148b94:scripts/eval_compendium_ablation.py > scripts/eval_compendium_ablation.py
git show 7148b94:scripts/eval_channels_ab.py > scripts/eval_channels_ab.py

# 2) 看 339 集的答案文本主口径（脚本自带）
#    .venv\Scripts\python.exe scripts\eval_compendium_prod_ab.py --limit 339 --json data\knowledge\_audit\compendium_prod_ab_339.json
#    前置：Ollama localhost:11434 有 bge-m3

# 3) 跑 compendium 测试（沙箱下要指定可写 basetemp）
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe -m pytest tests\compendium_rag\ -q --basetemp=tmp_pytest_cmp
```

已知的环境坑（照 `architecture.md §7` / `计划书_增量补充新剧情` §4）：
- 配置必须显式：只做“300cn 生产口径”时 `$env:CMPRAG_LEX_WEIGHT='1.0'; $env:CMPRAG_RRF_K='1'`；做 339 集对照时要**两边同配置**并写进报告快照；
- 本机有多个 checkout，必须确认 `compendium_rag.__file__` 指向 `src/`（否则读数全废，11-15 文档与此前多次踩过）；
- 别用 `python -m compendium_rag.cli rebuild` 替代抽取（只读缓存，缺的 1,546 块不会进图，`计划书_增量补充新剧情` §4.7）；
- 别用 `rebuild_from_cache` 覆盖 `graph.json`（会回退人工别名/规范名裁决，`architecture.md §4.3` 的 2026-10-22 补测：卡卡尼亚焊组 118→204、4 个规范名回退）。

---

## 6. 需要你拍板的决策点

| # | 问题 | 选项 | 建议 |
|---|---|---|---|
| Q1 | 向量路要不要等 W0 增量新剧情完成？ | ①现在就在旧 3695 块上接（索引只覆盖 70%，图无新章）②等 W0 完（可能要花云端额度/时间） | **等 W0**。否则读数不可比、接完还得重来 |
| Q2 | 零种子的查询（门控关门）要不要走向量兜底？ | ①不（保持现门控：闲聊不注入剧本）②要（纯向量能答“哑谜的姐姐…”这类没链接到实体的问题；但可能给“推荐个电影”注入无关块） | **先不**；如要，须单独设计门控（如向量 top1 相似度阈值）并单独立项 |
| Q3 | 最终候选是否允许向量块绕过 `topical` 字面过滤？ | ①不（生产行为不变，只用向量给 topical 候选排序）②允许 vector top-k 直接进池 | **先不**。先量“不绕过”的增益；这是 11-15 的 0.752 与生产之间最大的鸿沟 |
| Q4 | 是否顺手修 `data/characters/wu_ming_zhe.json` 的 `entity_aliases: null`（导致在场重排失效）？ | ①否（另一件事）②是（数据修复，另开任务） | **另开任务**；本方案只在 W1 报告里标注“grade 全 0” |
| Q5 | 要不要把 `CMPRAG_LEX_WEIGHT=1.0 / CMPRAG_RRF_K=1` 写进 `.env` 当生产值？ | ①保持现状（生产 k=60、无词面通道；评测脚本才设 1.0/1）②写入 `.env`（线上与评测同口径，但会改变线上行为） | **另行实验后再定**；本方案所有对照必须两边同配置并写明 |

> **2026-12-22 补记（已实测）**：
> - Q4 的「另开任务」**已做且被证伪** —— 把 `entity_aliases` 填上让 grade 生效后，
>   hit@3 从 206 → **50**（14.8%）；各种软加权也更差。**结论：不要改这张卡**。
>   见 `../refactor-2026/RAG数学审查_lex通道与grade证伪_20261222.md` §1。
> - Q5 的「lex」已以 **adapter 专用** 旋钮上线：`CMPRAG_ADAPTER_LEX_WEIGHT=4.0` +
>   `CMPRAG_ADAPTER_RRF_K=1`（**不改**共享的 `CMPRAG_LEX_WEIGHT` / `CMPRAG_RRF_K`，
>   评估脚本的冻结口径不受影响）。339 条 hit@3 **206 → 303（89.6%）**。
| Q6 | G2 `min_score` 是否在向量路稳定后开启？ | ①保持 `None`（默认关）②按标定选一个值开启 | **先保持 None**；W4 只产出候选值与扫描表 |
| Q7 | 范围：W5（文档回写）是否允许我现在就做？ | 是 / 否（等一起） | W5 零风险，建议先做；其余等 W0 |

---

## 7. 一句话总结

**四缺口已经修完（别再当待办）；真正待办的是把 11-15 实测指出的“向量路没接”落地**——但生产通路多了 `topical` 硬过滤 + `grade` 重排（且 grade 因 `entity_aliases: null` 当前恒 0）、PPR 只迭代 15 轮、`.env` 没有 `CMPRAG_*`（k=60、无 lex），所以 11-15 的 0.752 不能直接照抄；必须先在增量新剧情收尾（chunk_index 3,695/5,280、graph 停在 10-10）之后，用“走完整 `CompendiumSearcher.retrieve`”的 harness 重测，再决定接不接、权重多少。本文只出方案，未改代码。
