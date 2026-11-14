# 配置域视图（命名空间层）

> 建立日期：2026-11-14
> 归属：220 个字段（会话域 218 + 语音补口 2）不变、env 加载面不变，只是给它们加一层按域的只读切片。
> 配套：[涉及面总图 §2 配置的真实结构](../../../../../docs/refactor-2026/涉及面总图_v1_2026-11-13.md) · `tests/test_settings_namespaces.py`

---

## 0. 一句话

`roleplay.config.Settings` 仍是唯一的 env 加载面与唯一校验面；
本包提供 7 个 **frozen dataclass 只读视图**，让"哪个域读哪些字段"从 220 个扁平名字里显形。

```python
s = get_settings()
s.voice_engine                  # 老写法，永久可用，一个字没改
s.voice.voice_engine            # 新写法，语义完全等价
s.retrieval.plot_fuse_k         # 一眼看出这是检索域的字段
```

两者永远等价：视图是**纯切片**（每次访问现取、不缓存、不二次校验），
所以每个模块可以自己决定什么时候迁，迁到一半停下也不会出现两套真相。

---

## 1. 为什么不做物理拆分

这一节是给未来的自己看的——**别再来一次"把 Settings 拆成 7 个 pydantic 模型"的提案**。

| 事实（AST 实测，2026-11-14） | 数字 |
|---|---|
| `roleplay.config` 的 fan-in（src 内直接 import 它的模块） | **25** |
| `scripts/` 里 `import roleplay.config` 的脚本 | **72** |
| Settings 字段总数 | **220** |
| 其中**只有 1 个模块读**的字段 | **162**（名义全局、实质域私有） |
| 只有 2-3 个模块读 | 27 |
| ≥4 个模块读（真正全局） | 7 |
| src 内零读者 | 15（其中 8 个仍被 `scripts/` 读） |

拆模型 = 25 个模块 + 72 个脚本同时改，只换来"看起来更干净"。
而这些字段里 162 个本来就只服务一个模块——**真正的问题是归属没有显形，不是字段太多**。

所以做法是加法：**命名空间视图**。它同时满足两个互斥的诉求：

- 想看清归属的人：`settings.voice.xxx`，一眼就知道该域只用这些。
- 不敢动的人：`settings.xxx` 原样保留，可以永远不改。

---

## 2. 七个域各自读什么（实测）

读者数按模块计（`src/` + `scripts/`，排除 `config.py` 自身对 `llm_profile_for` 的间接读取）。
**这是 2026-11-14 的实测快照**；重构期间各域在动，数字会漂——需要最新值时按 §7 重跑，不要照着表背。

| 域 | 字段数 | 多读者字段 | src 零读者 | 主要读者（括号内=读了几个本域字段） |
|---|---|---|---|---|
| `.app` | 9 | 5 | 0 | `main`(5) · `api/llm_config`(4) · `core/llm/factory`(4) · `compendium_rag/pipeline`(3) · `core/knowledge/factory`(3) |
| `.llm` | 9 | 2 | 0 | `config`(8，经 `llm_profile_for`) · `api/llm_config`(1) · `compendium_rag/pipeline`(1) · `core/knowledge/embedder`(1) |
| `.retrieval` | 115 | 34 | 4 | **`core/knowledge/factory`(80)** · `api/deps`(18) · `api/knowledge`(8) · `scripts/build_plot_graph`(9) |
| `.memory` | 15 | 1 | 0 | `api/deps`(8) · `core/knowledge/factory`(7) · `core/knowledge/extractors`(1) |
| `.conversation` | 22 | 0 | 1 | **`api/deps`(15)** · `core/emotion/detector`(4) · `core/orchestrator`(1) · `models/chat`(1) |
| `.voice` | 39 | 26 | 2 | `core/voice/settings`(23) · `core/voice/service`(15) · `core/voice/engines/audio8`(12) · `core/voice/voice_reply`(6) · `core/voice/profiles`(5) |
| `.channel` | 9 | 1 | 0 | `channels/qq_onebot`(8) · `main`(2) |

**读这张表能看出的三件事：**

1. **`.retrieval` 不是"一个域"，是"知识库的化身"。** 115 个字段里 80 个只服务
   `core/knowledge/factory.py`（含 74 处 `getattr`）。所以拆知识库域之前，
   配置必须先有落点——这就是本包存在的直接原因。
2. **`.conversation` 22 个字段里 15 个只被 `api/deps.py` 读。** 它们实质是
   *对话流水线的特性开关*，不是散落的全局配置；`api/deps.py` 是它们的唯一装配者。
3. **`.app` 9 个字段里有 5 个是多读者。** 真·全局只有这里——其余六域的字段
   绝大多数只服务一两个模块。

---

## 3. 归属规则（可机械复核）

规则写在 `tests/test_settings_namespaces.py::expected_domain`，与本文一致且**独立于生成器**重写了一份；
两者不一致会当场红灯。

```
app           app_name debug cors_origins static_no_cache rate_limit_per_minute
              llm_provider llm_model llm_api_key llm_base_url
                └─ 端点身份跨 5-11 个模块共享（compendium_rag / knowledge / emotion / llm / api），
                   放进 llm 域会迫使其他域反向依赖 llm。"和谁说话"是全局事实。

llm           llm_* cloud_* max_tokens_per_reply ollama_base_url
                └─ 只管"怎么生成"。端点身份在上面的 app。

retrieval     rag_* plot_* graph_* compendium_* web_*
              embedder embed_model embed_dim chunk_size top_k
              knowledge_dir characters_dir chroma_persist_dir
              enable_web tavily_api_key
              ingest_allowed_roots allowed_ingest_hosts enable_url_ingest

memory        memory_* profile_* longterm_* session_memory_*
              event_extract_enabled enable_session_memory
                └─ 只描述记忆的**生命周期**，不描述检索通道。

conversation  emotion_* live2d_* repetition_guard_* refine_*
              enable_dynamic_followups enable_history_summary history_summary_threshold
              murmur_enabled character_card_path prompt_config_path max_message_length

voice         voice_* whisper_* stt_* tts_* edge_tts_* qq_voice_*
                └─ qq_voice_* 归语音而非渠道：它描述"何时出声、用哪个音色"。

channel       qq_*
                └─ 只回答"消息从哪来、谁可以说话"，不含一条生成/检索参数。
```

**三个容易判错的地方**（都已在测试里显式钉住）：

- `top_k` 有 19 个读者（含 13 个 scripts），但它是"检索注入条数"——归 `.retrieval`，不是 `.app`。
- `max_tokens_per_reply` 语义是"回复长度硬闸"，归 `.llm`；它只在端点被判为本地时
  取代 `cloud_max_tokens_per_reply`。
- `qq_voice_group_enabled` 被 `channels/qq_onebot.py` 与 `core/voice/voice_reply.py`
  同时读，语义归属仍是 `.voice`。

---

## 4. 15 个"零读者"字段：必须分两档

涉及面总图 §2.3 把这 15 个字段笼统列为"死配置"。**实测其中 8 个仍被 `scripts/` 读取**，
照那份名单直接删会打挂 `scripts/build_graph.py` 与 `scripts/build_plot_graph.py`。
所以本包用 `deprecated` 元数据把它们分成两档，并在测试里断言两档的说明文字不同。

| 字段 | 档 | 真实读者 | 处置 |
|---|---|---|---|
| `graph_cache_dir` `graph_extract_batch` `graph_extract_max_tokens` `graph_extract_timeout` | 零读者(src) | `scripts/build_graph.py` | 脚本仍依赖，**不能删**；新代码不要读 |
| `plot_cache_dir` | 零读者(src) | `scripts/` 下 14 个抽取/审计脚本 | 同上 |
| `plot_extract_concurrency` `plot_extract_max_tokens` `plot_extract_timeout` | 零读者(src) | `scripts/build_plot_graph.py` | 同上 |
| `emotion_jina_model` | 真死 | 无 | `emotion_classifier_backend` 从未切到 jina 后端 |
| `plot_semantic_rerank_enabled` `plot_semantic_rerank_min` `plot_semantic_rerank_top` | 真死 | 无 | **语义重排路径疑似已不可达**——删前须查证，别当垃圾清 |
| `plot_semantic_zh_enabled` | 真死 | 无 | 块级中文翻译索引通道未接线 |
| `tts_default_format` | 真死 | 无 | 格式实际由 `voice_audio8_response_format` 决定 |
| `voice_request_timeout` | 真死 | 仅 `tests/test_config.py` 借它验证越界拒绝 | 实际超时用 `voice_audio8_timeout` |

查阅方式：

```python
s.retrieval.deprecated_fields()   # {字段名: 为什么零读者}
```

---

## 5. 怎么用

### 5.1 只是读配置（推荐写法）

```python
from roleplay.config import get_settings

s = get_settings()
top_k = s.retrieval.top_k              # 新代码建议这样写：读者一眼知道归属
engine = s.voice.voice_engine
```

### 5.2 老写法不用改

```python
top_k = get_settings().top_k           # 永久有效，语义完全相同
```

### 5.3 新增字段时

1. 在 `roleplay/config.py` 的 `Settings` 里加字段（**唯一的定义处**）。
2. 在对应域视图里加同名字段，`default` 与 `ge/le/gt/lt` **照抄**，
   注释一并搬过去（实测数据是项目最贵的资产）。
3. 若归属一眼看不出来，在 `tests/test_settings_namespaces.py::_EXPLICIT` 里
   补一条并写清理由——否则测试会以"规格里没有归属"失败。

漏第 2 步会被 `test_every_settings_field_is_covered` 抓住；
第 2 步抄错默认值/约束会被 `test_view_defaults_match_settings` /
`test_view_constraints_match_settings` 抓住。

### 5.4 不要做的事

- **不要**在视图上加校验逻辑。校验只有一处（pydantic 在 `Settings`），
  两处校验会立刻开始漂移。
- **不要**缓存视图实例（`cached_property` / 模块级变量）。往 frozen 的 pydantic
  实例里塞缓存会污染 `model_dump` 的可预期性，为省几次属性读取不值得。
- **不要**在 `config.py` 模块级 import 本包。`config` 必须是依赖图最底层
  （72 个脚本的最早 import 入口），全部改成 `Settings` 属性内部的延迟 import。

---

## 6. 测试守什么

`tests/test_settings_namespaces.py`（42 条）：

| 编号 | 守的性质 | 对应测试 |
|---|---|---|
| a | 视图能构造，且**逐字段**等于源 Settings | `test_view_values_equal_source_settings`、`test_view_reflects_environment`（env→视图整链） |
| b | 视图里没有别的域的字段 | `test_no_cross_domain_fields`、`test_views_are_disjoint`、`test_no_view_declares_phantom_field` |
| c | 220 个字段全被覆盖 | `test_every_settings_field_is_covered`、`test_coverage_count_matches_source`、`test_field_ownership_matches_spec` |
| d | 15 个零读者字段有明确 deprecated 标注 | `test_dead_fields_are_marked_deprecated`、`test_deprecated_marks_distinguish_script_readers` |
| e | 默认值与 `ge/le/gt/lt` 约束逐字段一致 | `test_view_defaults_match_settings`、`test_view_constraints_match_settings` |
| f | 原注释里的实测数据**逐字**存活 | `test_priced_comments_survived_the_move`、`test_no_comment_bulk_lost` |
| — | 硬约束不动摇（env 前缀 / frozen / 单例 / 无带默认值 getattr） | `test_env_prefix_and_settings_shape_unchanged`、`test_get_settings_is_still_a_cached_singleton`、`test_no_getattr_with_default_in_new_code` |

其中 (e)(f) 两项超出了交付要求，但它们是这次搬运**唯一无法靠 review 发现**的错误类型：
把 `le=20000` 抄成 `le=2000`、把"300 题 53.7%"整段吞掉，都不会报错。

---

## 7. 想复现 §2 的数字

`docs/refactor-2026/_coupling_audit2.py` 是原始审计脚本。只想要本表这一份时，
按下面这段重算（它和写本文件时用的是同一段逻辑）：

```python
import ast
from collections import defaultdict
from pathlib import Path

from roleplay.core.settings import DOMAIN_VIEWS

ROOT = Path(".")
fields = set()
tree = ast.parse((ROOT / "src/roleplay/config.py").read_text(encoding="utf-8"))
for node in ast.walk(tree):
    if isinstance(node, ast.ClassDef) and node.name == "Settings":
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                fields.add(item.target.id)

consumed = defaultdict(set)
for path in list((ROOT / "src").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py")):
    if "__pycache__" in path.parts:
        continue
    try:
        t = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        continue
    where = path.relative_to(ROOT).as_posix()
    for n in ast.walk(t):
        # 直接属性访问 + 字符串形式的 getattr（两者都要算，否则会漏掉 74 处）
        if isinstance(n, ast.Attribute) and n.attr in fields:
            consumed[n.attr].add(where)
        if (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "getattr"
                and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant)
                and n.args[1].value in fields):
            consumed[n.args[1].value].add(where)

for domain, view in DOMAIN_VIEWS.items():
    names = view.field_names()
    per_module = defaultdict(int)
    for name in names:
        for module in consumed.get(name, ()):
            per_module[module] += 1
    multi = sum(1 for n in names if len(consumed.get(n, ())) >= 2)
    zero = [n for n in names if not consumed.get(n)]
    top = sorted(per_module.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    print(f"{domain:13s} fields={len(names):3d} multi={multi:2d} zero={len(zero)}")
    print("   ", ", ".join(f"{m}({c})" for m, c in top))
```

**注意**：`llm_temperature` / `llm_top_p` / `llm_repetition_penalty` / `cloud_*` /
`max_tokens_per_reply` 在 `config.py` 内部只经 `llm_profile_for()` 的方法体读取，
所以把它们从 `config.py` 排除后，扫描器会报"0 读者"。它们是**活配置**，不是死配置
（`test_live_fields_not_marked_deprecated` 专门守这一点）。
