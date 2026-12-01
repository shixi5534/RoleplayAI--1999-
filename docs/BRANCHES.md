# 分支说明（Git 分支职责与状态）

> 更新：2026-12-01
> 为什么有这个文件：`git branch.description` 只在**本地** config 里，`git push` 不会带走。
> 换机器/换人 clone 时看不到"哪个分支能开发、哪个只读"，所以在这里留一份权威说明。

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

---

## 相关文档

- [`docs/refactor-2026/README.md`](refactor-2026/README.md) — 重构文档总索引与进度
- [`docs/refactor-2026/语言选型评估_Go-Rust_2026-11-30.md`](refactor-2026/语言选型评估_Go-Rust_2026-11-30.md) — 语言选型评估 + §11 实测 + §12 P0 修复记录
- [`docs/refactor-2026/涉及面总图_v1_2026-11-13.md`](refactor-2026/涉及面总图_v1_2026-11-13.md) — 耦合实测与地雷清单
- [`PROJECT_MAP.md`](../PROJECT_MAP.md) — 项目文件索引
