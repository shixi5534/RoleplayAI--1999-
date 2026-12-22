# 分支说明（Git 分支职责与状态）

> 更新：2026-12-22
> 为什么有这个文件：`git branch.description` 只在**本地** config 里，`git push` 不会带走。
> 换机器/换人 clone 时看不到"哪个分支能开发、哪个只读"，所以在这里留一份权威说明。

---

## 当前远端状态（2026-12-22 复核）

| 分支 | 远端 SHA | 说明 |
|---|---|---|
| **`refactor/baseline`** | `ca67f37` | **主线，已推**（`dd77190 → ca67f37`，11 个 commit；此前「本地领先 143」已作废） |
| `origin/main` | `d1de5b8` | 初始骨架，1 个 commit |
| `origin/plotrag/M0` | `102b1da` | 旧发布线，冻结 |
| `refactor/baseline-snapshot` / `refactor/frontend-layout` | `daa2ff4` / `f52044c` | 只读参考 |

**标签**：`pre-push-20261222` = 推送前 `e3e26db`（回滚锚，`git reset --hard pre-push-20261222`）；
`rag-rrf-lex-20261222` = `ca67f37`（本轮检索层口径）。

---

## 分支总览

| 分支 | 远端 | 职责 | 能否提交 |
|---|---|---|---|
| **`refactor/baseline`** | ✅ `origin/refactor/baseline` | **主开发分支**。refactor-2026 解耦重构 + P0 性能修复都在这里 | ✅ **是，只在这里开发** |
| `plotrag/M0` | ✅ `origin/plotrag/M0` | 剧情 RAG 的**旧发布线**，已冻结 | ❌ 冻结，只作历史 |
| `refactor/baseline-snapshot` | ✅ `origin/refactor/baseline-snapshot` | 重构基线快照点（`daa2ff4`）：117 项未提交改动 + 耦合审计报告 | ❌ 只读参考 |
| `refactor/frontend-layout` | ✅ `origin/refactor/frontend-layout` | 最早期版本库骨架（`f52044c`），仅历史留存 | ❌ 已被 baseline 取代 |
| `main` | ✅ `origin/main` | 初始骨架（`d1de5b8`，仅 1 个 commit） | ❌ 不再使用 |

> 2026-12-01 之前，`refactor/baseline-snapshot` 与 `refactor/frontend-layout` **只存在于本机、从未推送**，
> 属于单点故障。现已全部推到远端。

---

## `refactor/baseline` 上的关键节点

| 时间 | 内容 |
|---|---|
| 2026-11-13/14 | refactor-2026 解耦重构：`core/types.py`、`core/settings/` 7 域视图、`core/voice/`、`knowledge/channels/` + registry。`check_layers` 违规 24 → 17 |
| 2026-11-30 | Go/Rust 语言选型评估（`docs/refactor-2026/语言选型评估_Go-Rust_2026-11-30.md`） |
| 2026-12-01 | ① 清理 111 个误跟踪的 pytest 临时文件，全部历史推上远端；② mypy 实测（236→126，零真 bug）；③ **语义索引重建**（9021→14247 块，修复生产静默停用的语义通道）；④ **P0 性能修复**：embedder 同步路径连接池 |
| 2026-12-22 | **检索层**：RRF 融合分当排序次级键 + 开 vector(w=3) 与 lex(w=4,k=1) 通道 → 339 条 hit@3 **43 → 303 (89.6%)**；注入层 6 条不变量；grade 在场重排被证伪。**防护**：`.gitignore` 新增 41 行（backups 349MB / tmp 产物 / 隐私 `profile.json`）。**清理**：431 个一次性脚本、289 个已删文件、151 个旧 graph 快照。文档：docs 压缩落库（31 份）+ 三篇 RAG 审查 |

---

## 相关文档

- [`docs/refactor-2026/数学优化空间推导_2026-12-05.md`](refactor-2026/数学优化空间推导_2026-12-05.md) — 检索链路性能优化（含否定结论）
- [`docs/refactor-2026/极限优化与不变量证明_2026-12-10.md`](refactor-2026/极限优化与不变量证明_2026-12-10.md) — 已落地等价变换与剩余瓶颈
- ⚠️ 2026-12-17 归档：`refactor-2026/` 其余 10 份（重构计划书、涉及面总图、语言选型评估、语音-Audio8 专项、前端模块化报告…）与 `measurements/` 全部移到 `backups/docs-20261217-pre-compress/`（原文未删，只是不再在 docs/ 里）；清单见 [`docs/CLEANUP_20261217.md`](CLEANUP_20261217.md)
- [`PROJECT_MAP.md`](../PROJECT_MAP.md) — 项目文件索引
