# RAG 接口清单（实测版）

> **整理时间**：2026-11-27
> **基线**：本机运行态，`GET /openapi.json` 实测 **61 个端点**，其中知识域 **14 个**
> **核验方式**：`app.openapi()` 导出 + `TestClient` 真实调用（响应形状均为实测输出，不是从源码推断）
> **适用范围**：`src/roleplay/`（主应用）三套 RAG + `src/compendium_rag/`（独立库）
>
> ⚠️ 本文只描述**接口契约**。指标口径与调参理由见 [`../compendium-rag/CHRONICLE.md`](../compendium-rag/CHRONICLE.md)、
> [`architecture/ARCHITECTURE.md`](architecture/ARCHITECTURE.md)。（原 `RAG_SYSTEM_DESIGN.md` 已于 2026-12-17 归档至 `backups/docs-20261217-pre-compress/`）

---

## 0. 一句话定位

RAG 在本项目**不是"一个接口"**，而是**五条并列的知识通道 + 一层可热切换的注册表**。
所有检索最终都由 `ChannelRegistry.retrieve()` 统一调度，HTTP 层只是调试/管理窗口。

```
                         ┌──────────────────────────────────────┐
POST /chat ──► Orchestrator._gather_context()                    │
                         │  逐通道调 registry.retrieve(name=单条)│
                         ▼                                      │
              ┌──────────────────────┐                          │
              │   ChannelRegistry    │  data/knowledge/channels.json（热切换）
              └──────────┬───────────┘                          │
      ┌────────┬─────────┼──────────┬──────────┐                │
      ▼        ▼         ▼          ▼          ▼                │
 lore_vector plot_graph lore_graph compendium  web              │
 (向量)      (剧情图谱)  (关系图谱)  (剧本原文)  (联网)          │
      │        │         │          │          │                │
      ▼        ▼         ▼          ▼          ▼                │
   分桶渲染：rag / plot / graph / cmprag 各自独立字符预算 ────────┘
```

**关键设计**：编排器**逐通道**调用 `registry.retrieve(enabled_channels=(name,))`，
而不是"调一次拿合并结果再按 metadata 分类"——合并后通道身份不可恢复，分桶预算会当场失效。

---

## 一、HTTP 接口（知识域，14 条，全部实测）

Base：`http://127.0.0.1:8000/api/knowledge`　（`start_server.bat` 固定 8000）
统一前缀 `/api/knowledge`，tag 均为 `knowledge`。

### 1.1 检索类

#### `GET /api/knowledge/search` —— 向量库检索（调试）

| 项 | 内容 |
|---|---|
| 参数 | `q`（必填，≥1）· `top_k`（默认 3，1–20）· `ns`（逗号分隔命名空间）· `hybrid`（默认 true） |
| 限流 | ✅ `rate_limit`（60 次/分/IP） |
| 底层 | `KnowledgeBase.asearch(q, top_k, namespaces, hybrid)` |

响应（实测）：

```json
{
  "query": "十四行诗",
  "hybrid": true,
  "results": [
    {
      "text": "【相关角色档案（无名者互动对象） > 九、十四行诗（Sonetto） > 2. 外观与象征物…】",
      "score": 0.9734,
      "namespace": "lore_wu_ming_zhe",
      "meta": {
        "source": "file",
        "path": "…\\data\\lore\\wu_ming_zhe\\相关角色档案.md",
        "title": "相关角色档案",
        "format": "md",
        "character_id": "wu_ming_zhe",
        "section": "相关角色档案（无名者互动对象） > 九、十四行诗（Sonetto） > 2. 外观与象征物（符号系统完整对应）",
        "namespace": "lore_wu_ming_zhe",
        "id": "lore_wu_ming_zhe-8278",
        "ts": 1795675159.9011724
      }
    }
  ]
}
```

> `meta.section` 是**标题路径**，可直接溯源到 md 里的具体小节。

#### `GET /api/knowledge/plot-graph/search` —— 剧情图谱检索

| 项 | 内容 |
|---|---|
| 参数 | `q`（必填，**max_length=200**）· `character_id`（可选）· `top_k`（默认 3，1–20） |
| 关闭时 | **404**（不是 500）：`"剧情图谱未启用（ROLEPLAY_PLOT_GRAPH_ENABLED=false）"` |
| 未构建 | **404**：提示先跑 `scripts/build_plot_graph.py` |

> `max_length=200` 是硬约束：不限长时超长 query 会在 HTTP 请求行阶段被 uvicorn 拒绝，
> 客户端拿到的是"连接被重置"而非可读 4xx（验收 R17 实测复现）。

`results[]` 比 `/search` 多一个 `edge` 字段（关系边证据，`via=plot_graph|plot_lexical`）。

#### `GET /api/knowledge/graph/entity` —— lore 图谱实体邻域

| 项 | 内容 |
|---|---|
| 参数 | `q`（必填，1–200）· `character_id`（可选）· `hops`（默认 1，1–3） |
| 返回 | `{query, seeds[], nodes[], edges[]}`；`nodes[].seed=true` 标记种子实体 |
| 关闭时 | **404** |
| 典型耗时 | 实测 **1008.8ms**（3846 实体图加载 + 1 跳遍历） |

这条是**人工校验抽取质量**用的主力接口——`edges[]` 带 `confidence` 与 `evidence` 条数。

### 1.2 统计类

| 端点 | 参数 | 实测响应要点 |
|---|---|---|
| `GET /stats` | — | `{"counts": {namespace: 条数}}`，见下方实测值 |
| `GET /graph/stats` | `character_id?` | `exists/stale/stats{entities,edges,by_type,top_degree…}` |
| `GET /plot-graph/stats` | `character_id?` | **不报错**：关闭时返回 `{exists:false, enabled:false, note:"…"}` |

`/stats` 实测（2026-11-27）：

```json
{"counts": {
  "persona": 1, "events": 0, "web": 0, "episodic": 0, "docs": 0,
  "events:wu_ming_zhe": 6,
  "lore_wu_ming_zhe": 472,
  "lore_wu_ming_zhe_spoken": 54
}}
```

`/graph/stats` 实测：`entities=3846 · edges=3608 · zero_degree_entities=1175`，
`by_type` 前四：角色 1951 / 地点 532 / 物品 455 / 组织 422。

> **注意**：这是 **lore 图谱**（`graph_wu_ming_zhe.json`，54MB）。
> **不是** compendium 图谱（7033 实体 / 27110 边）——两套完全不同，别混。

### 1.3 通道管理（热切换）

#### `GET /api/knowledge/channels`

响应形状是**前端硬契约**（改名即破前端）：

```json
{
  "channels": [
    {"name":"lore_vector","label":"知识库向量检索","kind":"vector","kind_label":"向量检索","enabled":true,"available":true,"note":""},
    {"name":"plot_graph","label":"剧情记忆图谱","kind":"graph","kind_label":"图谱检索","enabled":false,"available":false,"note":"剧情图谱未启用或未构建（ROLEPLAY_PLOT_GRAPH_ENABLED + build_plot_graph.py）"},
    {"name":"lore_graph","label":"角色关系图谱","kind":"graph","kind_label":"图谱检索","enabled":true,"available":true,"note":""},
    {"name":"compendium","label":"剧本原文检索","kind":"corpus","kind_label":"原文检索","enabled":true,"available":true,"note":""},
    {"name":"web","label":"联网检索","kind":"web","kind_label":"联网检索","enabled":false,"available":true,"note":""}
  ],
  "active": ["lore_vector", "lore_graph", "compendium"]
}
```

**`enabled` 与 `available` 必须分开**（本设计核心）：
- `enabled` = 用户勾选（意图）
- `available` = 这台机器能不能跑（事实：.env 开关 + 构建产物）
- 合成一个布尔值 → 用户看到灰开关时，不知道该改 `.env` 还是跑构建脚本

#### `PUT /api/knowledge/channels`

```jsonc
// 新前端（多选）
{"enabled": ["lore_vector", "compendium"]}
// 旧前端（单选，仍兼容）
{"active": "lore_vector"}
```

- **立即生效**：落盘 `data/knowledge/channels.json` 后，**下一个请求**就按新集合走，无需重启
- 未知通道名 → **422**（不静默丢弃，否则面板显示"已保存"而实际没启用）
- 空数组 → **允许**，语义是"显式全关"（刻意不回落默认）

### 1.4 导入类

| 端点 | 形态 | 关键约束 |
|---|---|---|
| `POST /ingest` | JSON | `type: file\|url\|sqlite\|directory`；路径须在 `ingest_allowed_roots` 内；URL 须 https + host 白名单 |
| `POST /upload` | multipart | `file` + `ns` + `character_id?`；**上限 64MB**（流式写入，超限 413）；自动注入 `doc_id=uuid4` |
| `POST /web-ingest` | JSON | `query` + `max_results`(1–20)；受 `enable_url_ingest` 全局 kill-switch |

**当前生效值**：`ingest_allowed_roots=./data/knowledge`、`allowed_ingest_hosts=''`（空）、
`enable_url_ingest=False` → **URL 与 web-ingest 当前全部 403/422 拒绝**，只有 `upload` 与
`ingest(type=file)` 可用，且路径必须落在 `./data/knowledge` 下。

### 1.5 文档级管理

| 端点 | 参数 | 说明 |
|---|---|---|
| `GET /documents` | `ns`（默认 `docs`） | 按 `meta.doc_id` 聚合；无 doc_id 的归 `doc_id="legacy"`（title="历史数据"） |
| `GET /chunks` | `ns` + `doc_id`（必填） | 某文档全部块；`doc_id=legacy` 取无 doc_id 的全部 |
| `DELETE /documents/{doc_id}` | `ns` | 按 doc_id 批量移除并落盘；`legacy` 是合法取值 |

> ⚠️ **`doc_id="legacy"` 陷阱**：实测 `ns=lore_wu_ming_zhe` 有 **118 块**落在 legacy
> （42701 字符），包含全部手工整理的 md。想按文档删除这些，只能 `DELETE /documents/legacy`，
> **但会连同其他所有无 doc_id 的条目一起删**。用 `filter_remove(path=…)` 更安全（见 §5）。

---

## 二、Python 接口（进程内，真正被编排器调用的）

### 2.1 通道路由

```python
from roleplay.core.knowledge import build_channel_registry, ChannelRegistry
from roleplay.core.knowledge.ports import RetrievalContext

registry = build_channel_registry(settings)          # 组合根，见 factory.py

ctx = RetrievalContext(
    query="十四行诗是谁",
    character_id="wu_ming_zhe",
    enabled_channels=("lore_vector",),   # 单条；None=按注册表启用集合；()=全关
    max_chunks=3,
    character_card=card_obj,             # 必须传卡：命名空间与在场重排都靠它
)
res = await registry.retrieve(ctx)
# res.chunks  : list[RetrievedChunk]
# res.trace   : list[RetrievalTraceEntry]  ← 三层漏斗全记
# res.degraded / res.degrade_reason
```

**通道选择三层优先级**（不要合并语义）：

| 层 | 条件 | 语义 |
|---|---|---|
| 1 | `ctx.enabled_channels is not None` | 本次请求显式指定（含 `()` = 全关） |
| 2 | 否则 | 注册表启用集合（用户勾的，已落盘） |
| 3 | 启用集合为空 | **什么都不跑**（刻意不回落默认） |

### 2.2 五条通道契约

| name | label | kind | 底层实现 | 不可用原因 |
|---|---|---|---|---|
| `lore_vector` | 知识库向量检索 | vector | `KnowledgeBase.asearch` | 知识库未装配 |
| `plot_graph` | 剧情记忆图谱 | graph | `PlotGraphRetriever.retrieve` | `ROLEPLAY_PLOT_GRAPH_ENABLED=false` |
| `lore_graph` | 角色关系图谱 | graph | `GraphSearcher.retrieve` | `ROLEPLAY_GRAPH_ENABLED=false` |
| `compendium` | 剧本原文检索 | corpus | `CompendiumSearcher.retrieve` | 未启用 / `data/compendium_rag` 缺失 |
| `web` | 联网检索 | web | `WebChannel._search` | — |

**每条通道都遵守同一套护栏**（`channels/base.py` 模板方法）：

```
enabled() == False  → trace.skip_reason="unavailable"
超时（kb_channel_timeout=12s）→ degraded, "timeout after 12.0s"
任意异常            → degraded, 绝不向上抛
CancelledError      → 原样上抛（取消是调用方意图，不是故障）
命中 0 条           → skip_reason="no_candidate"（不是故障，但要看得出"跑了没货"）
```

### 2.3 直接调底层（脚本/调试用）

```python
# lore 向量库
from roleplay.core.knowledge import build_knowledge_base, lore_namespace
kb = build_knowledge_base(settings)
hits = await kb.asearch("查询", top_k=3, namespaces=[lore_namespace("wu_ming_zhe")],
                        hybrid=True, candidate_mult=30)

# 写入（带 doc_id 才能文档级管理）
from roleplay.core.knowledge import ingest_file
ingest_file(kb, "data/lore/wu_ming_zhe/x.md",
            namespace="lore_wu_ming_zhe", character_id="wu_ming_zhe",
            chunk_size=600, extra_meta={"doc_id": "uuid…"})

# 精确删除（比 DELETE /documents/legacy 安全）
kb.filter_remove("lore_wu_ming_zhe",
                 lambda it: (it.get("meta") or {}).get("path") == "绝对路径.md")
```

### 2.4 compendium_rag（独立库，不 import roleplay）

```python
# 方式一：进程内
from compendium_rag.config import get_settings as cmprag_settings
from compendium_rag import pipeline as P
s = cmprag_settings(); kb = P.load_kb(s); g = kb.graph
eid = g.resolve("阿尔卡纳")                  # 实体消歧（含别名）
edges = g.neighbors(eid)                     # 132 条边
res = kb.retriever.retrieve("查询", top_k=6) # 端到端 RRF + PPR

# 方式二：CLI（推荐，UTF-8 输出）
$env:PYTHONPATH="src"
python -m compendium_rag.cli query  "阿尔卡纳的来历" --top-k 6
python -m compendium_rag.cli entity "阿尔卡纳" --limit 40
python -m compendium_rag.cli stats
```

**CLI 全部子命令**：`corpus` / `chunks` / `sample` / `extract` / `build` / `rebuild` /
`stats` / `query` / `entity`

**`query` 参数**（G1/G2 修复后）：

| 参数 | 作用 |
|---|---|
| `--top-k` | **只控输出条数** |
| `--pool-top-n` | 融合候选池宽度，默认 `max(top_k*4, 24)`（与改造前逐位等价） |
| `--vector-min-score` | 向量余弦下限，**默认不启用** |
| `--no-vector` | 关掉向量通道 |
| `--json` | JSON 输出 |

> ⚠️ `--vector-min-score` 别照抄 BGE 模型卡的 `[0.6,1]`：本仓库 bge-m3 中文语料
> 实测分布 **0.32–0.67 / 中位 0.50**。

---

## 三、配置项（`RetrievalSettings` 域，实测生效值）

`roleplay.config.Settings.retrieval` → `core/settings/RetrievalSettings`（114 字段，79 个只被 factory 读）。

### 当前生效值（2026-11-27 实读）

```ini
# ---- 向量检索 ----
top_k               = 3          # ROLEPLAY_TOP_K（注入条数）
chunk_size          = 600
rag_hybrid          = True
rag_hybrid_alpha    = 0.45       # 0=纯BM25  1=纯向量
rag_hybrid_candidates = 30       # 候选池倍数；top_k 小时靠它兜噪声

# ---- 嵌入 ----
embedder            = ollama
embed_model         = bge-m3     # 多语言；nomic-embed-text 是英文单语，实测 -3.7pt
embed_dim           = 768        # ⚠️ 注意：settings 报 768，实际向量 1024
knowledge_dir       = ./data/knowledge

# ---- 通道 ----
kb_channel_timeout  = 12.0       # 单通道超时；compendium 首次懒加载需 1-3s
kb_compendium_warmup = True

# ---- lore 图谱 ----
graph_enabled            = True
graph_max_chunks         = 3
graph_context_max_chars  = 1200

# ---- compendium ----
compendium_enabled           = True
compendium_max_chunks        = 3
compendium_context_max_chars = 2800    # 单块均 ~918 字，2800 只装得下 3 块
compendium_role_weight       = 0.3
compendium_graph_max_edges   = 100
compendium_rerank_pool       = 24

# ---- 剧情图谱 ----
plot_graph_enabled   = False     # 2026-10-23 关闭，被 compendium 取代
plot_max_chunks      = 6
plot_context_max_chars = 2400

# ---- 联网 ----
enable_web          = True
web_provider        = duckduckgo # 自动回退 bing
enable_url_ingest   = False      # ⚠️ kill-switch，当前关闭
ingest_allowed_roots = ./data/knowledge
allowed_ingest_hosts = ''        # ⚠️ 空 = 拒绝一切 URL 导入
```

> ⚠️ **2026-12-21/22 之后本机 `.env` 的生效值已不同于上表**（代码**默认值**没变，上表是默认值快照）：
> `ROLEPLAY_COMPENDIUM_CONTEXT_MAX_CHARS=3600`、`ROLEPLAY_GRAPH_CONTEXT_MAX_CHARS=2200`；
> compendium 适配层另开了 `CMPRAG_ADAPTER_VECTOR_ENABLED=true`、`CMPRAG_VECTOR_TOP=30`、
> `CMPRAG_ADAPTER_VECTOR_WEIGHT=3.0`、`CMPRAG_ADAPTER_LEX_WEIGHT=4.0`、`CMPRAG_ADAPTER_RRF_K=1`
> （**适配层专用**旋钮，与 `compendium_rag` 自己的 `CMPRAG_LEX_WEIGHT` / `CMPRAG_RRF_K` 分开，
> 不动 `KnowledgeBase.retrieve` 的评测冻结口径）。339 条 hit@3 43 → 303。
> 依据：`docs/refactor-2026/RAG结构与注入逻辑审查_20261221.md`、
> `…/RAG数学审查_向量通道上线_20261221.md`、`…/RAG数学审查_lex通道与grade证伪_20261222.md`。

### 一个已知的口径不一致（不是 bug，但要知道）

`embed_dim=768`（settings 默认）与实际写入的 **1024 维**不符——加载时靠
`_reembed_ns_if_needed` 检测样本维度自动重建。日志每次启动都会打：

```
知识库命名空间 lore_wu_ming_zhe 的嵌入器已变化（保存=ollama:bge-m3/1024，
当前=ollama:bge-m3/1024，样本维度=768），正在用当前嵌入器自动重建向量
```

**"保存/当前"相同却仍重建**，是因为比较的是「记录的身份」与「样本首条维度」——
两者语义不同却拼进同一句日志，读起来像误报。实质是一次全量重嵌（472 条 × ~1s）。

---

## 四、上下文预算（分桶，互不挤占）

`roleplay/core/persona_prompt.py` 四个独立构造函数，各自块头与预算：

| 函数 | 块头 | 预算 | 对应通道 |
|---|---|---|---|
| `build_rag_context` | 【角色资料库（你脑子里浮出来的片段）】 | — | `lore_vector` |
| `build_plot_context` | 【剧情记忆（你亲身经历过的事）】 | 2400 | `plot_graph` |
| `build_graph_context` | （关系脉络） | 1200 | `lore_graph` |
| `build_cmprag_context` | 【你亲历过的场景】 | 2800 | `compendium` |

**统一的分数闸**：`MIN_CONTEXT_SCORE = 0.05`（`persona_prompt.py:33`）对所有块生效。
低于此值直接丢弃——**这是 compendium 的 RRF 原始分（0.015–0.033）必须重映射的原因**，
否则通道召回了也全部被这道闸砍光。

---

## 五、运维速查

### 更新单个 wiki 文档并入库（本次实战流程）

```powershell
# 1) 备份
Copy-Item data\lore\wu_ming_zhe\相关角色档案.md `
         data\lore\wu_ming_zhe\相关角色档案.md.bak_$(Get-Date -Format yyyyMMdd)

# 2) 编辑 md …

# 3) 只重灌这一个文件（不要 --dir 整目录，会重复入库）
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -c @"
from pathlib import Path
from roleplay.config import get_settings
from roleplay.core.knowledge import build_knowledge_base, lore_namespace, ingest_file
s = get_settings(); kb = build_knowledge_base(s); ns = lore_namespace('wu_ming_zhe')
p = Path('data/lore/wu_ming_zhe/相关角色档案.md').resolve()
print('removed:', kb.filter_remove(ns, lambda it: (it.get('meta') or {}).get('path') == str(p)))
print('stored :', ingest_file(kb, p, namespace=ns, character_id='wu_ming_zhe', chunk_size=s.chunk_size)['stored'])
"@

# 4) 回归（离线层，不需要模型）
.\.venv\Scripts\python.exe scripts\verify_rag.py --skip-e2e
```

实测结果：`10 块 → 21 块`，命名空间 `461 → 472`，回归 `40/42`。

> ⚠️ **2026-12-22 清备注**：`scripts/verify_rag.py` 与 `scripts/ingest_lore.py` 已在 12-22 的
> 脚本清理里删除（`git show 9e7a4fa --stat`）。要复跑：`git show 9e7a4fa^:scripts/verify_rag.py > scripts/verify_rag.py`
> （同理取回 `ingest_lore.py`）。本节的命令与读数保留为**当时**的记录。

### 构建脚本对照

| 目标 | 命令 |
|---|---|
| lore 图谱 | `python scripts/build_graph.py --character wu_ming_zhe --build` |
| 剧情语料 | `python scripts/build_plot_graph.py --character wu_ming_zhe --build-corpus` |
| 剧情图谱 | `python scripts/build_plot_graph.py --character wu_ming_zhe --build-graph` |
| 剧情语义索引 | `python scripts/build_plot_index.py --character wu_ming_zhe` |
| compendium 图谱 | `python -m compendium_rag.cli build` / `rebuild` |
| 全库导入 | ~~`python scripts/ingest_lore.py …`~~ **12-22 已删**（取回见上注） |

### 健康检查清单

```powershell
curl http://127.0.0.1:8000/api/knowledge/stats          # 各命名空间条数
curl http://127.0.0.1:8000/api/knowledge/channels       # 五条通道 enabled/available
curl "http://127.0.0.1:8000/api/knowledge/graph/stats?character_id=wu_ming_zhe"
curl "http://127.0.0.1:8000/api/knowledge/search?q=十四行诗&ns=lore_wu_ming_zhe&top_k=2"
.\.venv\Scripts\python.exe scripts\verify_rag.py --skip-e2e   # 40/42 基线（脚本 12-22 已删，见上注）
```

---

## 六、已知缺口（如实记录，未修）

| # | 缺口 | 影响 | 定位 |
|---|---|---|---|
| G-1 | **compendium 无 HTTP 端点** | 14 条知识路由里没有 cmprag。面板看不到剧本原文通道的检索质量，只能用 CLI | `api/knowledge.py` 全文无 `compendium` |
| G-2 | **`/channels` 前端注释已过期** | `kb-api.js` 头部仍写"后端尚未实现/12 条路由"，实际已实现且是 **14 条**。注释会误导后续维护 | `frontend/js/domains/knowledge/kb-api.js:15`、`kb-panel.js:222` |
| G-3 | **`doc_id="legacy"` 混装** | `lore_wu_ming_zhe` 有 **118 块**无 doc_id，无法按文档精确删除 | `api/knowledge.py:473` |
| G-4 | **`RETRIEVAL_CASES` 里"你的母亲叫什么"必失败** | 该查询 top3 被 `朔日手记` 3 块 B 站转写抢占（0.987–1.0），正确答案（`对话场景示例>场景二`，0.964）排第 4。**与本次 md 扩充无关**（A/B 已证改动前后都失败） | `scripts/verify_rag.py:44`（**脚本 12-22 已删**） |
| G-5 | **检索追踪未接线** | `retrieval_trace.py` 完整实现（三层漏斗 + `logs/rag/trace-YYYYMMDD.jsonl`），但 `logs/rag/` 目录不存在，无人调用 `append_jsonl` | `core/knowledge/retrieval_trace.py` |
| G-6 | **`embed_dim=768` vs 实际 1024** | 每次启动全量重嵌，日志措辞把"身份相同"与"维度不同"混在一句里 | `core/settings/RetrievalSettings.embed_dim` |
| G-7 | **`enable_url_ingest=False` + 空 host 白名单** | `/web-ingest` 与 `ingest(type=url)` 当前全部不可用。是配置决定，非缺陷，但容易被当成"接口坏了" | `api/knowledge.py:95,145` |

---

## 七、文件索引

| 层 | 文件 |
|---|---|
| **HTTP** | `src/roleplay/api/knowledge.py`（643 行，14 路由）· `chat.py`（3 路由，RAG 的最终消费者） |
| **依赖注入** | `src/roleplay/api/deps.py`（`get_knowledge_base_dep` / `get_channel_registry_dep` / `get_graph_registry_dep` / `get_plot_graph_dep`，全部 `app.state` 单例缓存） |
| **通道注册表** | `core/knowledge/registry.py`（`ChannelRegistry`）· `ports.py`（`ChannelDescriptor` 六字段契约）· `channels/base.py`（模板方法护栏） |
| **五条通道** | `channels/lore_vector.py` · `plot_graph.py` · `lore_graph.py` · `compendium.py` · `web.py` |
| **向量库** | `core/knowledge/vector_store.py`（`KnowledgeBase.add/search/asearch/filter_remove/list_items/count`） |
| **导入管线** | `core/knowledge/document_ingest.py`（`chunk_markdown` 标题感知切块 · `ingest_file/url/sqlite/directory` · `lore_namespace`） |
| **图谱** | `graph_store.py` · `graph_search.py`（`GraphSearcher.retrieve`）· `graph_ppr.py`（PPR） |
| **compendium** | `core/knowledge/compendium_adapter.py`（`CompendiumSearcher` / `CompendiumRegistry`）→ `src/compendium_rag/`（独立库） |
| **提示词装配** | `core/persona_prompt.py`（四个 `build_*_context` + `resolve_knowledge_namespaces`） |
| **编排器** | `core/orchestrator.py:450 _gather_context`（注册表路径 / 遗留路径双轨） |
| **前端** | `frontend/js/domains/knowledge/kb-api.js`（端点封装）· `kb-panel.js` / `kb-render.js`（面板） |
| **CLI** | `scripts/build_graph.py` · `build_plot_graph.py` · `build_plot_index.py` · `src/compendium_rag/cli.py` · `scripts/eval_plot_rag.py`（`ingest_lore.py` / `verify_rag.py` 12-22 已删） |

---

## 附：数据资产实测规模

> **2026-12-22 复核**（下表除 compendium 两行外仍是 11-27 的读数）：compendium 语料 **5,280 块**、
> compendium 图谱 **22,855 实体 / 59,272 边**（12-21 增量重建；旧值 3695 / 7033 / 27110 已作废）。
> `events:wu_ming_zhe.json` 现有 **14 块**（原 6）；`channels.json` **已存在**（`lore_vector`+`lore_graph`+`compendium` 启用）。

| 资产 | 文件 | 规模 |
|---|---|---|
| lore 向量库 | `data/knowledge/lore_wu_ming_zhe.json` | **472 块**（7.5MB） |
| 语音 lore | `lore_wu_ming_zhe_spoken.json` | 54 块 |
| 长期记忆 | `events:wu_ming_zhe.json` | 6 块 |
| lore 图谱 | `graph_wu_ming_zhe.json` | **3846 实体 / 3608 边**（54MB） |
| 剧情语料 | `plot_corpus_wu_ming_zhe.json` | **14247 块**（21MB，**当前通道关闭**） |
| 剧情图谱 | `plot_graph_wu_ming_zhe.json` | **14931 实体 / 23345 边**（10MB，**当前通道关闭**） |
| compendium 语料 | `data/compendium_rag/chunks.json` | **3695 块** |
| compendium 图谱 | `data/compendium_rag/graph.json` | **7033 实体 / 27110 边 / 1609 关系类型**（11.5MB） |
| 通道配置 | `data/knowledge/channels.json` | **不存在**（首次启动按 available 自动种子，尚未落盘） |
