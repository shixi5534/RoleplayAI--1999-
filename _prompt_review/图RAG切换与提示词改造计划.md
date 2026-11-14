# 图 RAG 切换 + 提示词改造计划

> 状态：**批 1 + 批 2 + 批 3 + 批 4（方案 A）全部实施完成并已在 `.env` 生效**（2026-10-23）。
> 批 4 已按方案 A 拍板执行：`compendium_enabled=true` / `plot_graph_enabled=false` / `graph_enabled=true`，
> 并经正式链路（`build_services` → `build_orchestrator` → `_gather_context` → `_build_prompt`）验证。
> 生成时间：2026-10-23
> 涉及：`src/roleplay/`（接线 + 适配器）、`src/compendium_rag/`（只读调用，不修改）、`data/characters/wu_ming_zhe.json`（纯数据）
> 依据：本目录下 50 余个 `_probe_*.py` 的实测输出 + 逐行核验的源码事实。

---

## 实施记录（2026-10-23）

| 批次 | 状态 | 落点 |
| --- | --- | --- |
| 批 1 纯数据卡 | ✅ 完成 | `data/characters/wu_ming_zhe.json`（optimized 六字段 + `entity_aliases` 8 变体 + `knowledge_scope=[]` + `header_templates.cmprag` + 两个 pattern 收紧） |
| 批 2 接线（默认关） | ✅ 完成 | 新文件 `src/roleplay/core/knowledge/compendium_adapter.py`；改动 `config.py` / `factory.py` / `orchestrator.py` / `persona_prompt.py` / `deps.py` / `character_card.py`；新测试 `tests/test_compendium_adapter.py` |
| 批 3 开图 RAG 对照 | ✅ 完成 | 报告见 `_prompt_review/批3-四路对照报告.md`；**并修正了三处**：§3 A3 的在场硬排缺陷、cmprag 块头示例泄漏、lore 图谱指纹失配（见下文三条「批 3 修正」） |
| 批 4 旧路去留 | ✅ 完成（方案 A） | `.env`：`ROLEPLAY_COMPENDIUM_ENABLED=true`（7 项参数）、`ROLEPLAY_PLOT_GRAPH_ENABLED=false`、`ROLEPLAY_GRAPH_ENABLED=true`；备份 `.env.bak-20261023-preA`；正式链路验证见下 |

### 批 4 落地（方案 A：cmprag 替 plot、graph 保留）

用户拍板方案 A 后执行（2026-10-23 夜）：

| 开关 | 改前 | 改后 | 依据 |
| --- | --- | --- | --- |
| `ROLEPLAY_PLOT_GRAPH_ENABLED` | `true` | **`false`** | 批 3 实测 plot+graph 在整个查询集上 **0 次**命到她本人场景；plot 只输出关系边摘要（`A —关系→ B`），没有可引用台词 |
| `ROLEPLAY_COMPENDIUM_ENABLED` | 不存在 | **`true`** | cmprag 1.9 块/查询在场命中、切题率 94.4% |
| `ROLEPLAY_GRAPH_ENABLED` | 不存在（默认 false） | **`true`** | 指纹修好后与 cmprag 互补（关系边 + 原文片段）；`cmprag+graph` 4.1 块 |

同时写入 cmprag 7 项参数（`DIR/MAX_CHUNKS=3/CONTEXT_MAX_CHARS=2800/ROLE_WEIGHT=0.3/GRAPH_MAX_EDGES=100/RERANK_POOL=24`）
与 graph 4 项参数（`DIR/MAX_CHUNKS=3/CONTEXT_MAX_CHARS=1200`）。回滚 = 把这三个开关改回
`false/false/false`，代码无需改动。

**正式链路验证**（`_prompt_review/_probe_e2e_real_chain.py`，不手工拼装）：

- 装配：`plot_graph=None`、`graph_registry=GraphSearchRegistry`、`compendium=CompendiumRegistry`；
  `_plot_enabled=False` / `_graph_enabled=True` / `_compendium_enabled=True`。
- `_gather_context` 真实 5 路：`康斯坦丁` → rag=6, graph=3, cmprag=3（grades `[2,2,2]`）；
  `77号公路` → cmprag=3（grades `[1,0,0]`，该章她确实不在场）；`推荐个电影呗` → cmprag=0（门控正确）。
- `_build_prompt`：**system_blocks 5 块、拼接总长 9165 字** —— 人设 1244 / 语气 70 /
  【你记得的事】2409 / **【你亲历过的场景（剧本原文片段）】2773** / 【关系脉络】1137。
  四项检查全 `[OK]`（含 cmprag 块头、含 `（亲历场景` 标签、含 graph 块头、人设非默认）。
- 全量 pytest **1493 passed, 8 skipped**。

⚠️ 批 4 落地时发现并修掉一个测试脆弱点：`tests/conftest.py` 未钉死三个检索开关，
导致 `.env` 一打开图谱，`test_rag_graphrag_audit::test_lore_graph_search_is_wired_into_runtime`
（断言「默认必须关闭（零回归）」）就假失败。已按该文件既有的「LLM 端点钉死」同样思路，
把 `ROLEPLAY_PLOT_GRAPH_ENABLED` / `ROLEPLAY_GRAPH_ENABLED` / `ROLEPLAY_COMPENDIUM_ENABLED`
显式钉为 `false`，测试结果不再随本机 `.env` 漂移。

验收证据（批 1 + 批 2）：

- **逐字节零回归**：`_prompt_review/_baseline_render.py --cmp _prompt_review/_render_基线.json` → 8 个 case（含 rag/plot/graph/emotion/turn_25 组合）全部 `[OK]`。
- **全量测试**：`1493 passed, 8 skipped`（含新增 14 个适配层用例）。
- **隔离契约**：`tests/compendium_rag/test_independence.py` 通过，`src/compendium_rag` 一行未改。
- **端到端开启验证**：`_prompt_review/_probe_enabled_path.py`（真实 11.5 MB 图谱）——开关关 prompt_len=1610 / 开 4384，门控对 `推荐个电影呗`、`苹果手机怎么充电` 正确关门。

验收证据（批 3，模型 `cn:deepseek-v4.1-flash`，8 查询 × 5 臂 = 40 次真实调用，数据 `_arm_compare_guarded.json`）：

- **她在场命中率**：cmprag **1.9 块/查询** vs 旧三路 **0.0**（vector / plot+graph 在整个查询集上零命中她本人场景）。
- **上下文占比**：cmprag 40.0%，与 vector 36.0% / plot+graph 43.8% 同量级。
- **主题切题率**：94.4%（17/18）；修正前 72.2%，其中 `77号公路` 是 0/3。
- **检索延迟**：均 624ms / 最大 904ms（PPR 封顶 15 轮后，原 2.8s）。
- **端到端**：8 查询 × 5 臂全部在角色内、人设一致、无通用 AI 腔；块头示例泄漏修复后，「扇子/拿稳」类凭空细节归零。
- **lore 图谱指纹已修**（不重建，只重嵌 3846 条实体名向量 768→1024 维）：`plot+graph` 3.8→5.6 块、`cmprag+graph` 2.2→4.1 块，图谱通路首次真正工作。

### 批 3 修正：§3 A3 的「在场当硬主键」是设计缺陷（已改）

计划 §3 A3 原设计用 `grade`（她在场=2）作**全池**第一排序键。实测打穿：

- 她只占全语料 **1.98%**，却出现在 **74.7% 的图谱关联块**里 → grade=2 几乎恒为真、没有区分力。
- `77号公路那天到底发生了什么？`：全语料仅 8 块提到这条公路（7 块 grade=0、1 块 grade=1）。硬排把 RRF 第 13 名的 `复乐园`（grade=2，与公路无关）提到第一，**注入的 3 块里连「77号公路」都没有**；模型于是用人设先验编造「那天死了一个女孩，叫凯拉」——正是块头明令禁止的。
- 更深矛盾：`77号公路` 的 8 个块 grade 分布是 `{0:7, 1:1}`、`康斯坦丁` 的 64 个块 grade 分布是 `{0:58, ...}` —— **讲这些主题的场景里她几乎从不在场**，「在场」与「切题」在单键排序下天然互斥。
- 六种单键/加权融合方案（纯 RRF / `rrf*(1+w*grade)` / rank 线性 / 窗口提升 / 受限提升 / 全池硬排）实测**没有一种能同时保住两项**。

**定稿改为两级重排**（已落地在 `compendium_adapter.py`）：

```
① 切题：全语料里正文含种子名（含图谱别名，剔纯数字/单字）的块
   —— 必须扫全语料，因为唯一 grade>=1 的 77号公路 块（77号往事）不在 pool/24 内
② 在场：只在切题集内部按 grade 排；切题集为空才退回全池（由块头「你不在场，只能听来」兜住）
   —— 不能把池内非切题块并回来，否则又退回原失败模式
```

效果：主题命中率 72.2% → **94.4%**，`77号公路` 0/3 → **3/3**；在场仍保持 16/18。
同批修正：PPR 迭代 50 → 15 轮（12 条查询实测 top-3 **逐块 12/12 一致**，延迟 2.8s → 840ms）。

### 批 3 第二个修正：块头自己的示例成了编造素材（已改）

`header_templates.cmprag` 原示例是「片段是 `康斯坦丁：格蕾丝，扇子拿稳。` → ✓「她教我拿扇子，只说了两个字：拿稳。」」。
模型在回答「康斯坦丁对你来说是什么人？」时把这句**格式示例当成记忆原样复述**，
而注入块里没有「扇子」「拿稳」——**本该防编造的块头自己提供了编造内容**。

已换成不含剧情的抽象占位（`某甲/某乙` + 「下面的人名和事都是编的，只用来演示怎么说」），
块头 487 → 521 字。修复后 `_probe_header_fix.py` 实测泄漏词 **0**：
`康斯坦丁` 答「至于他对我来说到底算什么，我说不准，也记不清」、
`飞蛾` 答「这代号本身是怎么定下来的，片段里没写，我也不能瞎补」。

⚠️ **同源问题仍在 `header_templates.rag` 里**（「她教过我怎么拿扇子…」），
那是改造前既有内容，为保住关闭态逐字节基线本次刻意未动，待批 4 一并处理。

### 批 3 第三个修正：lore 图谱指纹（已修，方法与原建议不同）

原计划建议 `scripts/build_graph.py --rebuild`。**读源码后否掉了**——`--rebuild` 会先
`cache.clear()` + `gpath.unlink()`（先删图）再用 LLM 重抽 515 块，耗时以十分钟计且失败即丢图。
而失配的**只是实体名向量**（`nomic-embed-text` 768 维 vs 运行时 `bge-m3` 1024 维），
实体/边/别名是 LLM 抽取产物与嵌入器无关。

改为只重嵌向量（`_prompt_review/_fix_graph_fingerprint.py`）：清空 3846 条旧 vec →
`ensure_entity_vectors` 重嵌 134.0s → 更新指纹 → 复验 `check_fingerprint=True`。
文件 41.1 MB → 54.6 MB。图谱通路首次真正工作（`plot+graph` 3.8→5.6 块）。

---

## 0. 一句话结论

**换图 RAG 不是「加一个块头」的事。** 现在这套提示词管线有三处硬冲突会让 `compendium_rag` 召回的块**全部或大部分被丢弃**（分数被过滤门砍光、与向量库同组互砍、上下文预算装不下 1 块）。必须先修管线，再谈提示词文案；否则无论提示词写得多好，图 RAG 的资料都进不了模型上下文。

---

## 1. 现状基线（已核验）

### 1.1 两套 RAG 的隔离状态

| 项 | 事实 | 出处 |
|---|---|---|
| `src/roleplay` ↔ `src/compendium_rag` | **零 import，无任何运行时通路** | `tests/compendium_rag/test_independence.py` AST 断言；`scripts/audit_adv.py`、`scripts/audit_l4.py` 明文「N/A」 |
| 隔离契约（可执行） | 禁止 `import roleplay*`；禁止源码出现 `data/knowledge`、`data/lore`、`data/characters`、`plot_corpus_`、`plot_graph_`、`lore_wu_ming_zhe`、`graph_wu_ming_zhe`；禁止 `LEGACY_FIELDS` 里 19 个精确字段名（`plot_graph_enabled`/`plot_max_chunks`/`graph_enabled`/`graph_dir`/`graph_max_chunks`/`graph_entity_link_threshold` 等） | `tests/compendium_rag/test_independence.py` |
| 结论 | **接线只能放在 `src/roleplay` 侧**，compendium_rag 侧一行都不能改 | — |

### 1.2 图 RAG 家底

```
data/compendium_rag/
  corpus.json         151 章 / 115,823 行 / 2,521,139 字
  chunks.json         3,695 块（10.9 MB），平均 918 字/块
  graph.json          11.5 MB
  chunk_index.npz     14 MB
  entity_index.npz    26.8 MB
```

- 实体 7,033 个：`角色` 2023 / `物品` 2004 / `概念` 1207 / `地点` 1134 / `组织` 338 / `事件` 327
- 语料类别：`mainline` / `activity` / `character` / `anecdote` / `appendix_unbound` —— **无视频转写**（视频转写只存在于旧向量库 `data/knowledge/lore_wu_ming_zhe.json`，461 条里 354 条占 62.5% 字数）

### 1.3 无名者在图 RAG 里的位置

| 指标 | 数值 |
|---|---|
| 图谱别名 | `凯拉` / `塞西莉` / `无名者小姐` / `格蕾丝` / `淑女格蕾丝` / `无名者` |
| 关联块 | 80 块，关系边 213 条 |
| 关系样例 | `康斯坦丁 —关注→ 无名者` 1.849｜`康斯坦丁 —信任→ 无名者` 1.557｜`无名者 —使用→ 飞蛾` 1.289｜`维尔汀 —对立→ 无名者` 1.177 |
| 她说话人占比 | **73 / 3695 块 = 1.98%** |
| 涉及她（说话人 ∪ 正文） | **110 块 = 2.98%** |
| 图谱关联块中她在场 | 75 块里 56 块（**74.7%**）← 图谱关联质量远高于全库平均 |

她在场章节分布：

| 章节 | 总块数 | 她在场 | 占比 |
|---|---|---|---|
| 他者的悲哀 | 98 | 28 | **29%** |
| 地球上最后的夜晚 | — | 25 | — |
| 复乐园 | 93 | 13 | 14% |
| 77号往事 | — | 7 | — |
| 孤独之歌 / 远征记 / 唐人街影话 / 今夜星光灿烂 / 朔日手记 / 行于漫漫长路上 | 110/106/101/89/85/80 | **0** | 0% |

### 1.4 现用卡与人设提示词基线

`data/characters/wu_ming_zhe.json`（`_active.json` = `{"active": "wu_ming_zhe"}`）：

| 字段 | 字符数 | 备注 |
|---|---|---|
| `personality` | 153 | 第一个「。」在 index 105，band2 保留 106 字（完整句） |
| `behavior_rules` | 373（6 条） | 第 1 条与结构化规则 `identity_deny_ai` 重复 |
| `tone` | 95 | 意象约束与 `personality`/`behavior_rules` 三处重复 |
| `post_history_instructions` | 874 | 已含「末尾若另有【本轮长度】，以它给的句数为准」让位条款 |
| `core_anchors` | 101（5 条） | — |
| `character_book` | 692（`entries[0].content` 155） | 与 `identity_who` 重复 |
| `entity_aliases` | **`null`** | 字段已存在（`src/roleplay/models/character.py:169`，类型 `dict[str, list[str]]`） |
| `knowledge_scope` | `["lore_wu_ming_zhe","events","episodic"]` | `episodic` 是 0 条空库 |
| `prompt_config` | 7 键 | `header_templates` **只有 `rag`（349 字）** |

---

## 2. 四个硬冲突（实测证据）

### 冲突 1｜分数被过滤门全砍 ⚠️ 阻断级

`src/roleplay/core/persona_prompt.py`
- `MIN_CONTEXT_SCORE = 0.05`（L33）—— **绝对下限，对全部块生效**
- `_filter_chunks`（L83-117）：`usable = [c for c in chunks if c.score >= MIN_CONTEXT_SCORE and c.text.strip()]`

`compendium_rag` 输出的是 **RRF 原始分**（`src/compendium_rag/retriever.py` `rrf_fuse(channels, k=60)`），量级 0.015~0.033：

| 查询 | evidence RRF 分数 | 过 `_filter_chunks` | 重映射 0.6–1.0 后 |
|---|---|---|---|
| 维尔汀是谁 | 0.026 / 0.0257 / 0.0164 / 0.0164 / 0.0161 / 0.0159 | **0 / 6** | 4 / 6 |
| 77号公路那天发生了什么 | 0.032 / 0.032 / 0.0318 / 0.0318 / 0.0159 / 0.0154 | **0 / 6** | 4 / 6 |
| 康斯坦丁对你来说是什么人 | 0.0309 / 0.0164 / 0.0161 / 0.0161 / 0.0159 / 0.0159 | **0 / 6** | 1 / 6 |

**修法**：适配器统一重映射 `score' = 0.6 + 0.4 * (raw / max_raw)`。
与既有先例同口径：`src/roleplay/core/knowledge/plot_graph.py:73 FUSE_MIN_SCORE = 0.6`，`_fuse_channels`（L1254）把 RRF 融合分归一到 `[0.6, 1.0]`。

### 冲突 2｜与向量库同组互砍 ⚠️ 阻断级

`_score_group(meta)`（`persona_prompt.py` L50-80）：
```python
via = meta.get("via")
if via in ("plot_graph", "plot_lexical"): return via
ns = meta.get("namespace", "")
if ns.startswith("events"):  return "events"
if ns.startswith("profile"): return "profile"
return "vector"          # ← compendium 块落这里
```
`_filter_chunks` 的相对门：`RELATIVE_SCORE_GATE = 0.85`，组内 `score >= 0.85 * 组内 top1`。

→ compendium 块若 metadata 只带 `namespace="cmprag"`，会被归入 `"vector"` 组，与 461 条 `lore_wu_ming_zhe` **争同一个 0.85 相对门**。

**修法**：`_score_group` 增加一元分支
```python
if via == "cmprag":
    return "cmprag"
```
（`BUDGETED_SCORE_GROUPS = ("plot_graph","plot_lexical")` 视方案决定是否加入 `"cmprag"`。）

### 冲突 3｜预算装不下 ⚠️ 阻断级

- 图 RAG 单块平均 **918 字**
- `roleplay/config.py` `graph_context_max_chars = 1200`（L429），`persona_prompt.py` `_GRAPH_MAX_CHARS = 1200`（L274）

→ **1200 字只能装 1 块**。而实测「她在场」命中需要 3~6 个候选才能重排。

**修法**：新增独立配置
```
cmprag_max_chunks = 3
cmprag_context_max_chars = 2800
```
（不覆盖 `graph_*`，那条是给 `graph_wu_ming_zhe.json` 关系图谱用的，41 MB，`graph_enabled=False`。）

### 冲突 4｜她只占 1.98%

`top_k=6` 从 3695 块里挑 6 块，随机抽中「她在场」的期望是 0.12 块。必须靠锚定 + 在场重排把命中率拉起来（见 §3）。

---

## 3. 检索侧方案（A1–A6）

### A1｜门控：确定性，零 token

实测 17 条查询的种子链接结果：

| 查询 | 链接种子 | 应开门控 |
|---|---|---|
| 在吗 | 零种子 | 否 ✅ |
| 晚安 | 零种子 | 否 ✅ |
| 今天我什么都做不好 | 零种子 | 否 ✅ |
| 1+1等于几 | 零种子 | 否 ✅ |
| 帮我写个python快排 | 零种子 | 否 ✅ |
| 明天天气怎么样 | 零种子 | 否 ✅ |
| 你是谁 | 零种子 | 否 ✅ |
| 你还记得我吗 | 零种子 | 否 ✅ |
| 她最近怎么样 | 零种子 | 否 ✅ |
| 推荐个电影呗 | `电影`[概念:1.00:exact] | 否（需类型白名单） |
| 苹果手机怎么充电 | `苹果`[物品:1.00:exact] | 否（需类型白名单） |
| 维尔汀是谁 | `维尔汀`[角色] | 是 ✅ |
| 康斯坦丁对你来说是什么人 | `康斯坦丁`[角色] | 是 ✅ |
| 77号公路那天发生了什么 | `77号公路`[地点] + `77`[角色] | 是 ✅ |
| 飞蛾这个代号怎么来的 | `飞蛾`[物品] | 是 ✅ |
| 暴雨是什么 | `暴雨`[概念] | 是 ✅ |
| 基金会是什么组织 | `圣洛夫基金会`[组织:0.90:alias] | 是 ✅ |

**门控规则（两条，全部满足才开门）**
1. 实体链接非空（`res.graph_ok == True`）
2. 种子类型 ∈ `{角色, 地点, 事件, 组织}`

> ⚠️ 只靠「非空」不够：`推荐个电影呗`/`苹果手机怎么充电` 会误开。类型白名单是必需的。
> ⚠️ 门控实现位置：`GraphRetriever.retrieve()` 在 `src/compendium_rag/retriever.py:692` 设 `res.note = "实体链接零命中，图谱通道为空"`，`res.graph_ok = False` —— 这是天然信号，**adapter 侧读它即可，不需要改 compendium**。

### A2｜双种子锚定（query 种子 + 角色种子）

三模式对比（`graph_max_edges=100`，统计前 6 块是否涉及她）：

| 查询 | mode=query | mode=role | **mode=both（采用）** |
|---|---|---|---|
| 77号公路那天发生了什么 | 0/6 | 6/6 | **2/6** |
| 维尔汀是谁 | 0/6 | 6/6 | **3/6** |
| 康斯坦丁对你来说是什么人 | 0/6 | 6/6 | **3/6** |
| 飞蛾这个代号怎么来的 | 5/6 | 6/6 | **5/6** |
| 她最近怎么样 | 零种子→门控跳过 | 6/6 | 6/6 |

- `mode=role` 分数全是 `0.0246/0.0164/0.0164/0.0161/0.0161/0.0159` —— **所有查询完全同构**，5 条查询返回同一批块，话题区分度归零。**不可用。**
- `mode=both` 兼顾：保话题相关 + 把「涉及她」从 0/6 抬到 2~3/6。

**角色种子权重扫描（`mode=both`）**

| 权重 | 77号公路 | 维尔汀 | 康斯坦丁 | 飞蛾 | 推荐个电影 |
|---|---|---|---|---|---|
| 0.0 | 0/0/6 | 0/0/6 | 0/0/6 | 4/1/1 | 0/0/6 |
| **0.3** | 0/0/6 | **2/1/3** | 0/1/5 | **4/1/1** | 0/1/5 |
| 0.5 | 0/0/6 | 2/1/3 | 0/1/5 | 4/1/1 | 0/1/5 |
| 0.8 | 1/1/4 | 2/1/3 | 0/1/5 | 4/1/1 | 1/2/3（噪声上升） |
| 1.0 | 1/1/4 | 2/1/3 | 1/2/3 | 4/1/1 | 2/1/3（噪声上升） |

（格式：在场 / 仅提及 / 无关，各为 6 块中的条数）
→ **采用 `role_weight = 0.3`**（≥0.8 时闲聊查询开始被拉进「她主场」块，噪声上升）。

### A3｜召回后按「她在场」稳定重排 ★ 真正见效的一步

> ⚠️ **本节算法已被批 3 实测推翻，实现改用「两级重排（先切题、再在场）」。**
> 下面是原始设计，保留作为记录；为什么不能用、怎么改，见本文开头「批 3 修正」一节。
> 一句话：`grade` 当**全池**主键时，池底任意 grade=2 的无关块都会跳到第一，
> 把 RRF 语义整段作废 —— 实测 `77号公路` 因此注入的 3 块里连「77号公路」都没有。
> 现实现：先在全语料里取「正文含种子名」的切题集，**只在切题集内部**按 grade 排；
> 切题集为空才退回全池。主题命中率 72.2% → 94.4%，在场仍 16/18。

**定义**
```
grade(cid) = 2  若 chunk.speakers ∩ 角色名集合 ≠ ∅     （她在场，能说「我记得」）
           = 1  若 chunk.text 含任一角色名               （只需传闻口径「听说」）
           = 0  其它
```
角色名集合（8 个，见 A4）：`无名者` / `“无名者”` / `无名者&槲寄生` / `凯拉` / `塞西莉` / `无名者小姐` / `格蕾丝` / `淑女格蕾丝`

**算法**
```
pool = rrf_fuse(...)[:24]                     # 池取 24
head = stable_sort(pool, key=(-grade, 原序))[:6]   # 稳定排序，同档保 RRF 原序
```
（`offset` 不能打乱同档原序，否则同分块随机抖动，无法复现。）

**实测收益**（`role_weight=0.3`，top_k=6）

| 查询 | 重排前（在场/提及/无关） | **重排后** |
|---|---|---|
| 维尔汀是谁 | 2 / 1 / 3 | **6 / 0 / 0** |
| 飞蛾这个代号怎么来的 | 4 / 1 / 1 | **6 / 0 / 0** |
| 康斯坦丁对你来说是什么人 | 0 / 1 / 5 | **2 / 3 / 1** |
| 77号公路那天发生了什么 | 0 / 0 / 6 | **1 / 2 / 3** ← 该章她确实不在场，属事实正确 |
| 推荐个电影呗 | 0 / 1 / 5 | 1 / 2 / 3（门控应先拦掉） |

### A4｜角色名变体必须补全 ⚠️ A2/A3 的输入

语料里她的说话人名实际形态：

| 变体 | 块数 |
|---|---|
| 淑女格蕾丝 | 31 |
| 无名者 | 28 |
| **“无名者”**（带全角引号） | 11 |
| 凯拉 | 7 |
| **无名者&槲寄生**（合演） | 1 |
| 合计 | **73** |

图谱 `alias_index` 现有：`凯拉` / `塞西莉` / `无名者小姐` / `格蕾丝` / `淑女格蕾丝` / `无名者`
**缺**：`“无名者”`（11 块）、`无名者&槲寄生`（1 块）

现用卡 `entity_aliases` 是 **`null`** → 必须填：
```json
"entity_aliases": {
  "无名者": ["无名者", "“无名者”", "无名者&槲寄生", "凯拉", "塞西莉",
             "无名者小姐", "格蕾丝", "淑女格蕾丝"]
}
```

> ⚠️ 目前 `src/roleplay` 里**没有任何代码读 `entity_aliases`**（字段已定义在 `models/character.py:169`，但无消费方）。只填数据不接线 = 无效。接线属于 §5 的 adapter 工作。

> ✅ **已接线（批 2）**：`compendium_adapter.role_names_from_card(card)` 是首个消费方，
> 同时供双种子锚定（A2）与场判定（A3）使用。批 3 实测 8 变体全部命中
> （`_probe_enabled_path.py` 输出 `['“无名者”','凯拉','塞西莉','无名者','无名者&槲寄生','无名者小姐','格蕾丝','淑女格蕾丝']`）。

### A5｜章节锚作为补充信号（可选，P2）

她在场章节集中度：`他者的悲哀` 29%、`复乐园` 14%；`孤独之歌`/`远征记`/`唐人街影话`/`今夜星光灿烂`/`朔日手记`/`行于漫漫长路上` **全部 0 块**。

**做法**：`grade` 增加一档
```
grade == 1.5  若 chapter_title ∈ 主场章节集合  且 grade == 0
```
主场章节集合建议写成卡内数据（`character_book` 或 `entity_aliases` 同级的新键），不硬编码进代码。

### A6｜`graph_max_edges` 调优

| `graph_max_edges` | 表现 |
|---|---|
| 30（当前默认） | 77号公路第 4 位缺失 |
| **100（建议）** | 77号公路补上第 4 位；康斯坦丁多出候选 |
| 300 | 康斯坦丁 3/6 → 5/6 候选，77号公路 6 条边；边际收益递减，PPR 变慢 |

→ **建议 100**。

---

## 4. 提示词侧改造（纯数据，零代码）

### 4.1 块头模板

`src/roleplay/core/persona_prompt.py` 四处读 `header_templates`：L618 `profile`、L624 `rag`、L642 `plot`、L651 `graph` —— **块头文字全部可纯数据改，不改代码**。

现用卡 `header_templates` **只有 `rag`（349 字）**。需新增：

| 键 | 用途 | 口径要点 |
|---|---|---|
| `rag` | 旧向量库（方案②则停用） | 保留现有「不要编人名地名剧情」约束 |
| `cmprag` | **图 RAG 剧情片段** | 新口径：这是「你亲历场景的原文片段」，含说话人标签；**只能按片段里谁说了什么来讲，片段外一律不知道**；不得把别人的台词当成自己说的 |

> 关键差异：旧 `rag` 是「零散记忆碎片」，新图 RAG 是「有说话人归属的场景片段」。两者对模型的要求不同——后者能被误用成「我什么都记得」，必须显式约束「片段里没你出场的，你不在场，只能听说」。

### 4.2 人设卡 6 字段（已备两版 JSON）

产物：`_prompt_review/wu_ming_zhe.optimized.json`（完整版）/ `wu_ming_zhe.lean.json`（精简版）

| 字段 | 现用 | 优化 | Δ | 理由 |
|---|---|---|---|---|
| `personality` | 153 | **244** | +91 | band2 压缩只留第一个「。」前 → 首句必须自足完整；意象池扩到 8 个（+扇子/镜子/暗房）；「不重复」窗口明确为「最近十条」（对齐 `repetition_guard_window=8`） |
| `behavior_rules` | 373（6 条） | **287（5 条）** | −86 | 删第 1 条（与 `identity_deny_ai` 重复） |
| `tone` | 95 | **64** | −31 | 与 personality/behavior_rules 意象约束三处重复 |
| `post_history_instructions` | 874 | **1249 / 925** | +375 / +51 | 加「优先级高于所有资料块」+ 分工声明 + AI 味黑名单 8 类；完整版另有 5 组「不要这样/要这样」反例；补「片段之外不补细节」与 `cmprag` 块头对齐 |
| `core_anchors` | 101 | **100** | −1 | 微调 |
| `character_book.entries[0]` | 155 | **88** | −67 | 削成纯事实，删与 `identity_who` 重复的指令 |

**同时改（纯数据）**
- `entity_aliases`：`null` → 8 别名（见 A4）
- `knowledge_scope`：方案②下置 `[]`（图 RAG 不读它；`episodic` 是 0 条空库）
- `behavior_rules_structured` pattern 收紧：
  - `identity_deny_ai`: `AI|模型|开发者|机器人|程序|是不是真的|真人吗` → **`AI|人工智能|模型|大模型|机器人|程序|开发者|提示词|prompt`**
  - `past_crimes_understatement`: `杀|罪|过去|做过什么|那件事|77号公路|害过` → **`杀|杀人|罪|做过什么|那件事|77号公路|害过|手上有人`**

### 4.3 `band2` 压缩的已知代码缺陷

`src/roleplay/core/character_card.py` L52-59 `_one_line_summary`：取第一个「。！？；」为止，但 L57 有 `i + 1 <= 120` 门槛：

```python
# 门槛内 → 在第一个句末标点处完整断开
# 门槛外 → 退化为前 60 字硬截（可能截在半句中间）
```

实测三卡 band2 结果：现用卡保留 106 字（完整句）；完整版/精简版各 100 字（都在第一个「。」处完整断开）。**本次改卡规避了**，但代码层缺陷在别的卡上仍会发作。

---

## 5. 接线设计（`src/roleplay` 侧，全是加法）

### 5.1 新文件 `src/roleplay/core/knowledge/compendium_adapter.py`

```
职责：
  1. 进程级懒加载 compendium KB（11.5 MB graph + 14 MB npz + 10.9 MB chunks，只加载一次）
  2. 读卡内 entity_aliases → 角色种子
  3. 门控（零种子 / 种子类型白名单）
  4. retrieve() → 双种子 PPR → RRF → 在场重排
  5. 转换为 list[RetrievedChunk]（score 重映射到 0.6–1.0）

metadata 必须带：
  {"namespace": "cmprag", "via": "cmprag",
   "speakers": [...], "chapter_title": ..., "scene_title": ...,
   "grade": 2|1|0}
```

`RetrievedChunk` 定义在 `src/roleplay/core/rag/base.py`：
```python
@dataclass
class RetrievedChunk:
    text: str
    score: float
    metadata: dict = field(default_factory=dict)
```
→ **适配器只需构造这三个字段**，无需改 `base.py`。

### 5.2 配置（`src/roleplay/config.py`，env 前缀 `ROLEPLAY_`）

```
compendium_enabled: bool = False          # 总开关，默认关
compendium_dir: str = "./data/compendium_rag"
compendium_max_chunks: int = 3
compendium_context_max_chars: int = 2800
compendium_role_weight: float = 0.3
compendium_graph_max_edges: int = 100
compendium_rerank_pool: int = 24
```

### 5.3 `factory.build_services`

`src/roleplay/core/knowledge/factory.py:51` `build_services(settings=None) -> KnowledgeServices`（L30，字段 `knowledge_base / character_store / web_search / long_term_memory / user_profile / plot_graph / graph_registry`）

→ 新增字段 `compendium`，`compendium_enabled` 才构建，**try/except 吞异常**（与 L80 plot registry、L86 graph registry 同风格：「永不拖垮主链路」）。

### 5.4 `orchestrator` 第六路

`src/roleplay/core/orchestrator.py`：
- `_gather_context`（L335）：`asyncio.gather` 从 4 路扩到 5 路（L411），返回 5 元组
- 新增 `_compendium_retrieve(query, character_id)`，照 `_graph_retrieve`（L314）风格：未启用返回 `[]`，异常只 `logger.warning` 返回 `[]`
- `_build_prompt`（L416）：把 `cmprag_chunks` / `cmprag_max_chars` 传给 `build_roleplay_messages`（L444）与 `build_roleplay_prompt`（L462）

### 5.5 `persona_prompt.py` 加参数

`build_roleplay_messages(*, ..., cmprag_chunks=None, cmprag_max_chars=None)`（L704）
`build_roleplay_prompt(...)`（L753）同参数集
`_compose_prompt_parts` 的 `context_blocks` 增加 `cmprag` 块，位置在 `rag` 之后、`plot`/`graph` 之前（更好：取代 plot）

### 5.6 降级保证

`compendium_enabled=False` 时，渲染结果与当前**逐字节一致**。这是批 2 的验收标准。

---

## 6. 执行顺序（4 批，每批可独立回滚）

| 批 | 内容 | 回滚方式 | 验收 |
|---|---|---|---|
| **批 1**<br>纯数据 | `entity_aliases` + `knowledge_scope` + `header_templates.cmprag` + 6 字段文案 + 2 个 pattern | `git checkout data/characters/wu_ming_zhe.json` | 渲染无异常；band2 保留 100 字且完整断句；无新增矛盾指令 |
| **批 2**<br>只加开关 | §5 全部代码，`compendium_enabled=False` | `git checkout src/roleplay/` | **渲染结果与改动前逐字节一致**；`pytest` 全绿；`test_independence.py` 通过 |
| **批 3**<br>打开图 RAG | `ROLEPLAY_COMPENDIUM_ENABLED=true` + 6 个参数 | 关 env 变量即回滚 | 8 条查询四路对照（无 RAG / 向量 RAG / plot+graph / cmprag），她在场命中率、上下文占比、端到端回答质量 |
| **批 4**<br>定旧路去留 | 见 §7 拍板项 1 | — | — |

---

## 7. 待拍板（6 项）

> 更新（2026-10-23 全部完成）：**六项全部拍板并落地**。第 1 项已按方案 A 执行（批 4）。

### 1. 旧三路怎么处理？——✅ 已选**方案 A = ②的落地版**
- **① 并存**：cmprag + plot_graph + graph 三路都开（上下文预算压力大，`cmprag 2800 + plot 2400 + graph 1200 = 6400 字`）
- **② cmprag 替 plot_graph，保留 graph 关系边**（**推荐**）——两者都是剧情原文，但 cmprag 有 `speakers` 字段，可做在场重排，签名能力强得多；`graph_wu_ming_zhe.json`（54 MB）只出关系边，成本低价值高
- **③ cmprag 全替**（丢掉「康斯坦丁→信任→无名者」这类关系摘要）

> 批 3 数据支持 ②：plot+graph 在整个查询集上 **0 次**命到她本人场景（cmprag 1.9/查询），
> 且 plot 块只有关系边摘要、无可引用台词。图谱指纹修好后 `cmprag+graph` 占比 45.8%，
> 三路并存会推高上下文预算，故批 4 **关掉 plot_graph**（省 2400 字预算）而非三路并存。
>
> **已落地（方案 A）**：`ROLEPLAY_COMPENDIUM_ENABLED=true` + `ROLEPLAY_PLOT_GRAPH_ENABLED=false`
> + `ROLEPLAY_GRAPH_ENABLED=true`。正式链路实测 system_blocks 5 块 / 总长 9165 字
> （人设 1244 + 语气 70 + 记住的事 2409 + 亲历场景 2773 + 关系脉络 1137）。

### 2. 提示词用完整版还是精简版？——✅ 已选**完整版**
- 完整版 1249 字：含 5 组「不要这样/要这样」反例，效果更强，但**有照抄风险**（模型可能直接复读反例句式）
- 精简版 925 字：只有黑名单，无反例
- **建议**：先上完整版，若出现复读再降级为精简版。也可折中——只写 ✗ 不写 ✓。

> 已用完整版（`_prompt_review/wu_ming_zhe.optimized.json` 的 `post_history_instructions`）。
> 批 3 实测：完整版的反例**没有**出现复读；但反过来发现了**块头示例**被照抄（§「批 3 第二个修正」），
> 说明「示例即素材」这个风险在提示词任何位置都成立，不止 `post_history`。

### 3. 门控用哪种？——✅ 已选**①零种子 + 种子类型白名单**
- **① 零种子 + 种子类型白名单**（实测 17 条查询全通过，零 token）—— **推荐**
- ② 关键词表（要维护词表，且中文闲聊边界模糊）

> 落地时补了一条：纯白名单会误关 `飞蛾`（物品，mentions=5）这类确实该开门的查询，
> 故加「非白名单类型但 mentions>=5」的逃逸（实测 `飞蛾`5 开 / `电影`3 关 / `苹果`1 关）。

### 4. Ollama / bge-m3 能否常驻？——✅ 已确认常驻
compendium 的**向量通道**（`entity_index.npz` 26.8 MB + `chunk_index.npz` 14 MB，`embed_model="bge-m3"`, `embed_dim=1024`）依赖 Ollama。实测离线时退化为纯符号路径，召回质量明显下降（种子链接仍可用，但 `vector_channel` 空）。
→ 需要确认本地 Ollama 常驻，否则建议 `CMPRAG_` 侧显式配 `vector_min_score` 并接受降级。

> 本机 `http://localhost:11434` 有 `bge-m3:latest`，3846 条实体向量重嵌 134s 成功。
> 但**离线退化路径尚未在显式配置下验证**，若将来部署到无 Ollama 环境需补测。

### 5. 改卡前要不要 `.bak` 备份？——✅ 已备份
`data/characters/wu_ming_zhe.json` 是**唯一现用卡**（`_active.json` 指向它）。建议先 `Copy-Item wu_ming_zhe.json wu_ming_zhe.json.bak-20261023`。

> 实际备份在 `_prompt_review/wu_ming_zhe.json.orig-20261023`（15560 字节，改卡前原样）
> 与 `_prompt_review/wu_ming_zhe.json.before-header-20261023`（17495 字节，改块头前）。

### 6. 要不要顺带修 `_one_line_summary` 的 60 字硬截缺陷？——✅ 已修
`character_card.py:57` 的 `i + 1 <= 120` 门槛之外退化为前 60 字硬截，可能截在半句中间。本次改卡规避了，但代码层缺陷仍在。属独立小改动，可单开一批。

> 已改为：120 字内找句末标点；否则在窗口内回退到最近的软断点（`，、：；, : ; 空行`）收边，
> 都没有才用 120 字窗口。`tests/test_prompt_p2.py::test_one_line_summary` 两条断言仍通过。

---

## 8. 本次**没有**做的事

> 更新（2026-10-23，批 1–4 全部完成后）：以下清单是**计划编写时**（动手前）的状态，
> 保留作为基线记录。实际已按批 1/2/3/4 逐项实施，见文首「实施记录」。
> 仍未做的只剩两项：`header_templates.rag` 的同源泄漏示例、剧情语义索引重建
> （后者在 plot_graph 关闭后已不影响线上行为）。

- ❌ 未修改 `data/characters/wu_ming_zhe.json`
- ❌ 未修改 `src/roleplay/` 任何文件
- ❌ 未修改 `src/compendium_rag/` 任何文件（隔离契约禁止反向依赖）
- ❌ 未写入任何 `CMPRAG_` 环境变量
- ✅ 所有探针脚本在 `_prompt_review/`，只读，可重跑

---

### 8.1 批 3 新增的探针脚本

| 脚本 | 用途 |
|---|---|
| `_probe_arm_compare.py` | 四/五路对照主探针（`--llm env --base-url ... --max-tokens`；`--no-llm` 只算指标） |
| `_summarize_report.py` | 对照报告 → markdown 表 |
| `_show_answers.py` | 打印各臂回答（`--all` 全文） |
| `_probe_grounding.py` | 答案接地检查：回答里的关键细节是否真在注入块里 |
| `_probe_topical.py` | 主题命中率（注入块正文是否真含查询主题词） |
| `_probe_header_fix.py` | 块头示例泄漏检查（泄漏词应为 0） |
| `_probe_factcheck.py` | 逐块打印 `chapter_title/grade/score/speakers` + 正文 |
| `_probe_adapter_latency.py` | 适配器检索延迟分布 |
| `_probe_timing.py` / `_probe_iters.py` / `_probe_rank_stability.py` | PPR 耗时分解、迭代轮数、名次稳定性 |
| `_probe_topic_grade.py` / `_probe_t1h.py` / `_probe_t4.py` / `_probe_t5.py` / `_probe_two_stage.py` | 两级重排方案的逐步验证 |
| `_probe_fusion.py` / `_probe_rerank_variants.py` | 六种融合方案对比 |
| `_fix_graph_fingerprint.py` | lore 图谱指纹修复（重嵌实体名向量，不重建） |
| `_fix_header_example.py` | 替换 cmprag 块头里会泄漏的示例 |
| `_probe_gateways.py` | 检查 7863/7864 端点与 system 透传状态 |
| `_probe_gw_system.py` / `_probe_gw_system2.py` | 7863 system 丢弃的 `prompt_tokens` 取证 |

---

## 附录：探针脚本索引（均在 `_prompt_review/`）

| 脚本 | 用途 |
|---|---|
| `_probe_plan_check.py` | 8 条查询 × 加/不加角色名前缀的种子与分数对比 |
| `_probe_force_seed.py` | 强制 `Seed(无名者, 1.0)` 模拟 |
| `_probe_presence.py` / `_probe_presence2.py` | 她在剧本块里的出现形式、占比、章节分布 |
| `_probe_speakers.py` | 说话人名全部变体统计 |
| `_probe_anchor_modes.py` | 三锚定模式 × 三档 `graph_max_edges` |
| `_probe_rerank.py` | 角色种子权重扫描 + 在场重排验证 |
| `_probe_seedtype.py` | 种子实体类型分布（门控白名单依据） |
| `_probe_cmprag_quality.py` | 逐查询召回 + 自动链接种子实体 |
| `_probe_cmprag_anchor.py` | 强制锚定后命中率 |
| `_probe_cmprag_e2e2.py` | 三路端到端对照 |
| `_probe_corpus2/3/4.py` | 旧语料成分审计 |
| `_probe_purified.py` / `_probe_dense_sep.py` | 纯净语料检索对照 + 可分性阈值扫描 |

相关报告：
- `_prompt_review/无名者-提示词审计与优化建议.md`
- `_prompt_review/RAG联动实测报告.md`
- `_prompt_review/图谱RAG实测报告.md`
- `_prompt_review/完整版-实际渲染.txt` / `精简版-实际渲染.txt`
