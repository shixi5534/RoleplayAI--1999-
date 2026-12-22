# RAG 数学审查 第二枪：lex 词面通道上线 + grade 在场重排被证伪（2026-12-22）

> 承接 `RAG数学审查_向量通道上线_20261221.md`。上一轮：把 RRF 融合分用于排序 + 接向量通道，
> 339 条 hit@3 从 43 → 206（60.9%）。本轮做两件事：
> 1. 验证上一轮留给下一步的「grade 在场重排失效（entity_aliases: null）」建议 —— **实测是反效果，证伪**；
> 2. 接上词面通道（lex）—— 339 条 hit@3 **206 → 303（89.6%）**。
>
> 口径同上一轮：**本地 `data/eval_set_i/annotated.jsonl` 339 条**，gold = `ref` 块的文本
> 出现在 `retrieve(q, set(), qvec=...)` 的 max_chunks=3 里。**不是**官方 300 题口径。

---

## 1. grade 在场重排：证伪（上一轮的建议是错的）

上一轮写「修 `data/characters/wu_ming_zhe.json` 的 `entity_aliases: null` ⇒ 恢复在场重排」。
本轮真的把别名填上（图里 `无名者` 实体的 11 个别名 + 3 个说话人形态共 15 个名字）测了一遍：

| 配置 | hit@3 | hit@1 | MRR |
|---|---|---|---|
| 现状（`role_names` 空） | 206/338 60.9% | 120 | .467 |
| + 角色种子 只 `_role_seeds`（grade 关） | 204/338 60.4% | 119 | .462 |
| + grade 硬主键（**旧设计**） | **50/338 14.8%** | 23 | .101 |

**填上别名（grade 生效）反而从 206 掉到 50。**
原因还是「量纲/基数」：`grade≥1` 的块在切题候选里占 ~3,279+1,690 / 93,898（约 5%），
把 grade 当**硬主键**等于把 5% 的块无条件提到最前、把 RRF 名次整段作废。
再往下扫所有「软加权」的写法，**没有一种能超过 grade=0」**：

| 排序键 | hit@3 |
|---|---|
| 无 grade（现状） | 204 |
| `-fused·(1+a·grade)`, a=0.05…2.0 | 201, 202, 196, 194, 186 … 181（全面变差） |
| `fused + b·grade`, b=0.002…0.05 | 204, 202, 196, 186, 143, 76（全面变差） |
| `-fused` 然后 grade 当**平局键** | 204（无差别） |

⇒ **结论：不改 `entity_aliases`。** 「在场优先」的假设在**当前语料 + 当前候选结构**下
不成立（她出现在 74.7% 的关联块里，grade 几乎无区分力；上一轮 §1.2 早就分析过）。
计划书 Q4 的「另开任务」建议：**不要做**。若真想要「在场」信号，得先想清楚它该
乘在什么基上——本轮全部试法都不行，留给后续。

---

## 2. lex 词面通道：本轮的最大杠杆（60.9% → 89.6%）

### 2.1 事实

`compendium_rag.retriever.GraphRetriever.lex_index`（BM25 变体，字符 bigram/英文词）
**建好了、`KnowledgeBase.retrieve` 也在用**，但 `CompendiumSearcher` 从不调它
（上一轮计划书的「已知事实」也写了：生产通路只有 graph+mention，本轮上一枪才加 vector）。
本轮把它接进来，在 `adapter` 内部。

### 2.2 扫描（全 338 非空条）

`k` 与 `w_lex` 是**置换关系**（都能把 lex 头部名次差放大）：`k=60` 要把 `w_lex` 推到 64
（~lex 独占 89.3%）才到位；`k=1` 时 `w_lex=4` 就到位。取 `k=1` 的直觉是
「不再靠把单一通道权重推到压倒性」。采用 **`CMPRAG_ADAPTER_RRF_K=1`、`CMPRAG_ADAPTER_LEX_WEIGHT=4`**：

| 配置 | hit@3 | MRR |
|---|---|---|
| 上轮（g+m+v, k=60） | 206 / 60.9% | .4655 |
| + lex, k=60, w_lex=4 | 258 / 76.3% | .6371 |
| + lex, k=60, w_lex=16 | 281 / 83.1% | .7179 |
| + lex, k=60, w_lex=64 | 301 / 89.1% | .8072 |
| **+ lex, k=1, w_lex=4** | **303 / 89.6%** | **.809** |
| lex-only（其它通道权重 0） | 302 / 89.3% | .838 |

**消融**（k=1, w_lex=4, w_vec=3）：

| 去掉 | hit@3 |
|---|---|
| full | 303 |
| 去 graph | 304 |
| 去 mention | 302 |
| 去 vector | 301 |
| **去 lex** | **228** |

⇒ lex 是新主力；其它三通道此时贡献很小（去掉任何一个顶多 ±2）。但 vector 仍有 +2，
且并行结构不变（lex 缺失/报错只丢这一路）。
**折半验证**：even 150/169、odd 153/169；k=1 w_lex=4 的收益两半一致（+~15pt each）。

### 2.3 剩下的 36 个 miss（89.6% → ？）

- 全部 36 条 gold 正文里**都有**答案（`has_ans_in_gold=True` 36/36）；不是题的问题。
- gold 在 lex top30：32/36；在 vector top30：18/36；在 topical：28/36。
- 缺口 7 个只在 vector 里（lex30/vec30 都进）。**允许 lex top30 绕过 topical 字面过滤**（candidate union）
  可把 303 → 307（90.8%）；但那是另一条设计变更（计划书 Q3 =「先不」），**本轮不做**。
- 剩余 36 条属于「gold 在 lex 里排 4–29 名，被其它候选的融合分压过」——
  要把它们捞回来需重标定（本秩回归/per-query 校准），收益 ~1pt 以内，不值当。

### 2.4 稳定性 / 成本

- `lex_index` 是 **首次访问才构建**的 property：5,280 块实测 **2.2s**；
  → 已挂到 `factory._warmup_compendium` 启动预热（不预热就会落到第一句用户消息）。
- 单次 `lex_index.search(query, 30)` 实测 **12–21 ms**（与 PPR 同量级，可接受）。
- 冷启动（含建 lex 索引）5.49s / 热 72.9 ms（真 Ollama bge-m3，端到端 `CompendiumChannel.retrieve`）。
- 内存：tf 约 296 万条 token→(chunk→count) —— `LexicalIndex` 已在旧路径上被建过，**不是新开销**。

---

## 3. 代码改动（本轮）

| 文件 | 改动 |
|---|---|
| `src/compendium_rag/config.py` | 新增 `adapter_lex_weight`（`CMPRAG_ADAPTER_LEX_WEIGHT`，None⇒回退 `lex_weight`）、`adapter_rrf_k`（`CMPRAG_ADAPTER_RRF_K`，None⇒回退 `rrf_k`）——与共享 `lex_weight`/`rrf_k`（评估冻结口径）**分开** |
| `src/roleplay/core/knowledge/compendium_adapter.py` | `_lex_channel(query)`（失败→`{}`）；`_rrf_k(s)`；`_rrf_weights(s, has_vector, has_lex)` 加 lex；`retrieve` 里**仅当 lex 权重 > 0 才把 `"lex"` 放进 channels**（权重 0 时不加，否则 0 分候选会污染池） |
| `src/roleplay/core/knowledge/factory.py` | `_warmup_compendium` 里摸一次 `retriever.lex_index` → 把 2.2s 建索引挪到启动期 |
| `src/roleplay/core/text_norm.py` | **1 行**：`(?:[，、；：][ \t]*)+(\n)` 新规则（详见 §4）；与 RAG 无关，是既有 hypothesis 反例 |
| `.env`（gitignored） | `CMPRAG_ADAPTER_LEX_WEIGHT=4.0`、`CMPRAG_ADAPTER_RRF_K=1` |
| `tests/test_compendium_vector_channel.py` | +7 条（现 25 条）：lex 默认不碰 / 打开 / 回退共享权重 / adapter_rrf_k 优先 / lex 抛异常隔离 / lex_index 缺 / lex 高分排第一 |
| `scripts/eval_compendium_vector_channel.py` | 改成**四变体同一次跑**（gm_only_rrf / gm_vec_k60 / env_now / env_now_no_vec），输出 `data/knowledge/_audit/compendium_lex_vector_339_20261222.json` |

### 3.1 真路径实测（`CompendiumSearcher.retrieve`，四变体）

| 变体 | hit@3 | hit@1 | MRR |
|---|---|---|---|
| gm_only_rrf（g+m，融合分） | 68 / 20.1% | 37 | .1494 |
| gm_vec_k60（上轮终点） | 206 / 60.9% | 120 | .4670 |
| **env_now（本轮 .env）** | **303 / 89.6%** | 250 | .8136 |
| env_now_no_vec（同配置不传 qvec） | 301 / 89.1% | 269 | .8388 |

（`env_now` 与 `env_now_no_vec` 差 2 条 = vector 的边际贡献，与离线消融一致。）

---

## 4. 顺手修的 text_norm 反例（与 RAG 无关，但让全量测试红了）

全量 `pytest` 报 `tests/property/test_prop_text_norm_counterexample.py::test_p6_...` 红：
hypothesis 找到反例 `'， ，\n0'`（field=background）——规范化的"收敛深度应 ≤2 趟"被破了
（需 3 趟）。根因：`[，、；：]+([\n。！？；])` 只认**连续**分隔符，而 `'， ，\n0'` 的
两个分隔符中间夹一个空格 —— 空白归一后变 `'， \n0'`，空格又把它与 `\n` 隔开。
`_RE_TRAILING_SEP` 早已用 `[ \t]*` 容忍这种空档，这条没有。

第一版我把它写成 `(?:[，、；：][ \t]*)+([\n。！？；])`（对 `\n` 之外也放宽）→
P2 断言「新一次调用 == 旧实现收敛极限」红（`'， ，。'` 从旧极限 `'， 。'` 变 `'。'`，
**过度清洗**）。于是收窄为**只对 `\n`**：

```
text = re.sub(r"(?:[，、；：][ \t]*)+(\n)", r"\1", text)
```

对 `'， ，。'` 不动（旧极限保住），对 `'， ，\n0'` 一趟到位。
→ `test_prop_text_norm_counterexample.py` 79 passed；全量 2399 passed。
**这 1 行与 RAG 无关，可单独 revert。**
