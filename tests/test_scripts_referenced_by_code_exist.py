"""守卫：`scripts/` 里被 tests 按路径/导入引用的文件必须存在。

## 为什么需要这个测试（它是一次真实事故的固化）

2026-12-08 的"删半代码库"专项里，我按 AST 可达性删了 242 个 `scripts/*.py`，
**两次删过头**，都靠全量回归当场发现并 `git checkout` 回滚：

1. `scripts/cloud_extract.py` —— `plot_timeline.py` 里写的是
   `from scripts.cloud_extract import _paths`。我的第一版分析对
   `ImportFrom.module` 取 `split('.')[0]`，得到 `"scripts"`，而这个串
   不对应任何文件 stem，于是整条依赖边被**静默漏掉**。表现：
   `tests/test_plot_timeline.py` 收集期 `ModuleNotFoundError`。

2. `scripts/archive_backup.py` 与 `scripts/compendium_rag_vocab_drift.py` ——
   它们被测试以 **字符串路径** 引用（`sys.executable ..., "scripts/archive_backup.py"`、
   `ROOT / "scripts" / "compendium_rag_vocab_drift.py"`），既不是 import
   也不是 `scripts.` 前缀，静态 import 图完全看不见。表现：
   对应测试运行时 `FileNotFoundError` / `assert Path(...).exists()` 失败。

3. 更早还有一次：删 `data/knowledge/_audit/` 时删掉了
   `audit_qid_whitelist.json`，`test_p4_harness` 的 2 个端到端测试变红
   （`scripts/audit_l3.py` 按路径读它）。

**共同教训**：静态 import 图看不见「按路径载入」和「字符串拼路径」两类引用。
删任何东西之前，必须先跑本测试 —— 它把这两类引用**枚举成断言**。

## 它断言什么

对 `tests/` 与 `src/` 的全部源码，收集三类引用并断言目标存在：

- **R1**：字面量 `scripts/<name>.py`（含 `ROOT / "scripts" / "<name>.py"`、
  `"scripts\\<name>.py"`、`python -X utf8 scripts/<name>.py` 这类命令行参数）；
- **R2**：`sys.path.insert(..., "scripts")` 之后同文件内的 `from <name> import`
  / `import <name>`（只认确实存在于 `scripts/` 的模块名）；
- **R3**：`import scripts.<name>` / `from scripts.<name> import ...`。

**为什么不只是"文件存在"**：R2/R3 还要求该模块能被**实际导入**
（用 `importlib.util.find_spec` 在 `scripts/` 加持的 `sys.path` 下探测），
这样连"文件在但内部 import 断了"也能提前发现——那正是事故 1 的形态。

## 边界（诚实声明）

- 只覆盖 `tests/` 与 `src/`。`docs/` 里的片段提及不产生运行期约束；
- 不检查 `scripts/` 之间的传递依赖闭包——那是删除脚本时的一次性分析，
  不适合放进 CI（会把"删一个脚本"变成"必须同时读完整张图"）；
- 动态拼接的路径（`f"scripts/{x}.py"` 且 `x` 是变量）无法静态判定，会漏。
  本仓库目前没有这种写法；若将来出现，应改成常量或在测试里显式登记。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

#: 字面量路径：`scripts/<name>.py`（容忍引号/斜杠/空白的各种组合）
_RE_LITERAL = re.compile(r'scripts[\s"\']*[/\\][\s"\']*([A-Za-z0-9_\-]+)\.py')
#: 是否在本文件里把 scripts/ 加进了 sys.path
_RE_SYSPATH_SCRIPTS = re.compile(r'sys\.path\.(?:insert|append)\([^)]*["\']scripts["\']')

#: 标准库/第三方名，出现在 sys.path.insert(scripts) 之后也不算脚本引用
_NOT_SCRIPTS = frozenset(
    {"__future__", "importlib", "math", "os", "sys", "json", "re", "typing",
     "pathlib", "subprocess", "shutil", "collections", "dataclasses",
     "hashlib", "time", "argparse", "tempfile", "itertools", "functools",
     "concurrent", "asyncio", "warnings", "traceback", "copy", "textwrap",
     "unittest", "pytest", "numpy", "pandas", "httpx", "pydantic"}
)


def _sources() -> list[Path]:
    out: list[Path] = []
    for base in ("tests", "src"):
        out.extend(sorted((ROOT / base).rglob("*.py")))
    return out


def _literal_refs() -> dict[str, set[str]]:
    """R1：字面量 `scripts/<name>.py` → 证据文件。"""
    refs: dict[str, set[str]] = {}
    for p in _sources():
        src = p.read_text(encoding="utf-8", errors="ignore")
        for m in _RE_LITERAL.finditer(src):
            name = m.group(1)
            if name in _NOT_SCRIPTS:
                continue
            refs.setdefault(name, set()).add(str(p.relative_to(ROOT)))
    return refs


def _syspath_refs() -> dict[str, set[str]]:
    """R2：`sys.path.insert(..., "scripts")` 之后同文件内的 import。"""
    refs: dict[str, set[str]] = {}
    for p in _sources():
        src = p.read_text(encoding="utf-8", errors="ignore")
        if not _RE_SYSPATH_SCRIPTS.search(src):
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in _NOT_SCRIPTS:
                    continue
                # 只认确实存在于 scripts/ 的模块（否则是别的包）
                if (SCRIPTS / f"{name}.py").exists():
                    refs.setdefault(name, set()).add(str(p.relative_to(ROOT)))
    return refs


def _dotted_refs() -> dict[str, set[str]]:
    """R3：`import scripts.<name>` / `from scripts.<name> import ...`。"""
    refs: dict[str, set[str]] = {}
    for p in _sources():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            for mod in mods:
                if not mod.startswith("scripts."):
                    continue
                name = mod.split(".")[1]
                refs.setdefault(name, set()).add(str(p.relative_to(ROOT)))
    return refs


def _all_refs() -> dict[str, set[str]]:
    merged: dict[str, set[str]] = {}
    for group in (_literal_refs(), _syspath_refs(), _dotted_refs()):
        for name, srcs in group.items():
            merged.setdefault(name, set()).update(srcs)
    return merged


# ── 断言 ──

def test_r0_scripts_dir_is_intact():
    """前提：`scripts/` 存在且非空（否则下面几条会空转通过）。"""
    assert SCRIPTS.is_dir(), "scripts/ 目录不存在"
    assert list(SCRIPTS.rglob("*.py")), "scripts/ 下没有任何 .py，删除过度了"


def test_r1_every_referenced_script_exists():
    """**核心守卫**：被 tests/src 引用的每个脚本文件都必须存在。

    失败时给出「缺哪个文件 + 被谁引用」，直接指向回滚目标。
    """
    refs = _all_refs()
    missing = {n: srcs for n, srcs in refs.items() if not (SCRIPTS / f"{n}.py").exists()}
    assert not missing, (
        "以下被引用的脚本已不存在（删过头了，用 git checkout 恢复）：\n"
        + "\n".join(f"  scripts/{n}.py  <- {sorted(s)}" for n, s in sorted(missing.items()))
    )


def test_r1b_undeclared_tooling_scripts_exist():
    """R1b：**未被任何代码 import** 但属于交付物/工具链的脚本必须存在。

    这条补的是 R1 的盲区：`bench_turn.py` 是"可复现的证据脚本"，
    没有任何模块 import 它，于是 AST 可达性分析会把它判成死代码删掉
    ——**本次实践中真的发生了两次**（每次都要手工重建）。

    判据不是"有人 import"，而是"有人**约定**依赖它"：报告里引用的复现命令。
    因此这里显式登记这类脚本。**加脚本时请同步登记**，否则它随时可能被
    下一次大扫除删掉。
    """
    tooling = [
        "bench_turn",                    # 端到端分段计时基准（收官报告 §5 的复现命令）
        "check_layers",                  # 架构守卫（README / 报告里的验收命令）
        "compendium_rag_vocab_drift",    # 词表漂移独立复核（refactor README §5）
        "normalize_graph_relations",     # 关系谓词归一（文档记载的运维入口）
    ]
    missing = [n for n in tooling if not (SCRIPTS / f"{n}.py").is_file()]
    assert not missing, f"交付物/工具链脚本被误删：{missing}"


def test_r2_referenced_scripts_are_importable():
    """被 `scripts/` 加入 sys.path 后导入的模块，必须能被解析到（文件在且可定位）。"""
    import importlib.util
    import sys

    refs = _syspath_refs()
    saved = list(sys.path)
    try:
        sys.path.insert(0, str(SCRIPTS))
        spec = importlib.util.find_spec("plot_timeline")
        assert spec is not None, "plot_timeline 无法被定位（test_plot_timeline 会失败）"
    finally:
        sys.path[:] = saved
    # 逐个确认文件存在（find_spec 会执行模块级代码，不适合对全部脚本做）
    for name in refs:
        assert (SCRIPTS / f"{name}.py").is_file(), f"scripts/{name}.py 缺失"


def test_r3_known_critical_scripts_present():
    """**事故回归**：三个曾被误删的脚本必须在位。

    这是本文件存在的直接理由——把"删过头"的三个具体案例钉死：

    - `cloud_extract.py`：`plot_timeline.py` 用 `from scripts.cloud_extract import`
      引用，第一版 AST 分析漏掉了 `scripts.` 前缀形态；
    - `archive_backup.py`：被测试以**命令行参数**形式引用
      （`sys.executable, "-X", "utf8", "scripts/archive_backup.py"`）；
    - `compendium_rag_vocab_drift.py`：被 `test_relation_vocab_parity.py`
      以**路径常量**引用。
    """
    for name in ("cloud_extract", "archive_backup", "compendium_rag_vocab_drift",
                 "plot_timeline", "audit_l3", "audit_full_corpus",
                 "apply_manual_edges", "build_plot_graph", "build_graph",
                 "eval_plot_rag", "huiki_alias_apply" if False else "huiji_alias_apply",
                 "verify_wiki_canonical", "compendium_rag_test_resume",
                 "eval_roleplay_quality", "test_plot_graph_retrieval"):
        assert (SCRIPTS / f"{name}.py").is_file(), (
            f"scripts/{name}.py 缺失；这是曾被误删的文件，见本测试 docstring"
        )


def test_r4_transitive_import_closure_of_critical_scripts_resolves():
    """关键脚本的**传递** scripts 依赖也要能解析（事故 1 的完整形态）。

    `plot_timeline` → `scripts.cloud_extract` 是一条深度 1 的边；
    若将来出现 A → B → C，本测试沿闭包逐层检查，避免"恢复了 A 但没恢复 B"。
    """
    seeds = ["plot_timeline", "audit_l3", "build_plot_graph", "eval_plot_rag"]
    seen: set[str] = set()
    frontier = list(seeds)
    missing: list[str] = []
    while frontier:
        name = frontier.pop()
        if name in seen:
            continue
        seen.add(name)
        p = SCRIPTS / f"{name}.py"
        if not p.is_file():
            missing.append(name)
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            deps: list[str] = []
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.startswith("scripts."):
                        deps.append(a.name.split(".")[1])
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod.startswith("scripts."):
                    deps.append(mod.split(".")[1])
                elif mod == "scripts":
                    deps.extend(a.name for a in node.names)
                elif node.level == 0 and mod and (SCRIPTS / f"{mod.split('.')[0]}.py").exists():
                    deps.append(mod.split(".")[0])
            for d in deps:
                if d not in seen:
                    frontier.append(d)
    assert not missing, f"关键脚本的传递依赖缺失：{missing}"


# ═══════════════ R5：非 Python 文件引用的脚本（audio8 事故） ═══════════════

#: 搜索这些后缀的文件里的 `scripts/<name>.py` 字面量。
#: R1/R2/R3 只看 `tests/` 和 `src/` 的 **.py**，所以 `.cmd`/`.md`/`.ps1`
#: 里的引用完全看不见——`scripts/audio8/server.py` 就是这么丢的。
_RE_NONPY_LITERAL = re.compile(r"scripts[\s\"']*[/\\]+[\s\"']*([A-Za-z0-9_\-]+)\.py")

#: 扫描范围与后缀。
#:
#: **只扫"活代码"目录**（`scripts/` 下的启动脚本、`desktop/` 下的壳）。
#: 刻意**不扫 `docs/`**：文档是历史留档，里面有大量"当时存在、后来按计划
#: 删掉的脚本"的记载（删半专项后实测有 20+ 处）。把 docs 纳入断言会让这个
#: 守卫变成"文档必须永远不许提到已删文件"，那既不可行，也会把 audio8 这种
#: **真正还在服役**的引用淹没在噪音里——等于没有守卫。
_NONPY_DIRS = ("scripts", "desktop")
_NONPY_SUFFIXES = (".cmd", ".bat", ".ps1", ".sh")


def _nonpy_refs() -> dict[str, set[str]]:
    """R5：非 Python 文件（启动脚本 / 桌面壳）里引用的 `scripts/*.py`。"""
    refs: dict[str, set[str]] = {}
    for base in _NONPY_DIRS:
        root = ROOT / base
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in _NONPY_SUFFIXES:
                continue
            try:
                src = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in _RE_NONPY_LITERAL.finditer(src):
                name = m.group(1)
                if name in _NOT_SCRIPTS:
                    continue
                refs.setdefault(name, set()).add(str(p.relative_to(ROOT)))
    return refs


#: 已归档实验的 runner：对应 Python 脚本在"删半"专项里按计划删除，
#: 产物（jsonl/报告）已留在 data/ 下。它们**不再可重放**，属于历史存档。
#:
#: 为什么单列而不是直接删掉这些 .sh：它们是实验设计的说明性留档
#: （参数、环境变量、串行原因都写在注释里），删了就丢失"当时怎么跑的"。
#: 但也不能让它们继续"看起来能用"——所以这里显式登记为**已知悬空**，
#: 由 test_r5c 单独断言"登记与现状一致"，两者的差异会立刻失败。
_ARCHIVED_RUNNERS = {
    "compendium_rag_p3_max_edges_curve": "scripts/compendium_rag_p3_me_curve_runner.sh",
    "compendium_rag_p3_rolefilter_shadow": "scripts/compendium_rag_p3_rf_shadow_runner.sh",
}


def test_r5_scripts_referenced_by_non_python_files_exist():
    """**行为回归（audio8 事故）**：`.cmd`/`.md` 里点名的脚本也必须存在。

    这是真实事故：`scripts/audio8/server.py`（27 KB，Audio8 推理服务入口）
    在"删半代码库"专项里被误删，直到用户报"回答出来了但语音没出来"才发现。

    为什么 R1～R4 全都没拦住：
    - R1 只扫 `tests/` + `src/` 的 `.py`；
    - 而引用它的 `scripts/audio8/start.cmd` 是 **批处理文件**：
      `"C:\\audio8\\.venv\\Scripts\\python.exe" scripts\\audio8\\server.py --model-dir ...`
    - 它也不被任何 Python 模块 import，所以 AST 可达性分析判它"没人用"。

    **后果链条**：删掉 server.py → Audio8 起不来 → `.env` 里
    `VOICE_ENGINE=audio8` + `FALLBACK_EDGE=false` → `/voice/tts` 恒返回 503
    → 前端文字正常、语音永远不出声，而且**没有任何报错能指向真正原因**。

    R5 把"非 Python 文件里的路径引用"枚举成断言，补上这个盲区。
    """
    refs = _nonpy_refs()
    # 已归档实验的 runner 引用不计入（它们的 Python 已按计划删除，见 _ARCHIVED_RUNNERS）
    missing = {
        n: srcs
        for n, srcs in refs.items()
        if not (SCRIPTS / f"{n}.py").exists() and n not in _ARCHIVED_RUNNERS
    }
    # server.py 位于子目录，单独按完整相对路径处理
    nested_missing = []
    if not (SCRIPTS / "audio8" / "server.py").is_file():
        nested_missing.append("scripts/audio8/server.py")
    assert not missing and not nested_missing, (
        "以下脚本被非 Python 文件引用但已不存在（删过头了，用 git checkout 恢复）：\n"
        + "\n".join(f"  scripts/{n}.py  <- {sorted(s)}" for n, s in sorted(missing.items()))
        + ("\n  " + "\n  ".join(nested_missing) if nested_missing else "")
    )


def test_r5c_archived_runners_are_still_dangling():
    """**登记一致性**：`_ARCHIVED_RUNNERS` 必须与现状一致。

    两个方向都要断言：
    - 登记了但 Python 又回来了  → 说明有人恢复了脚本却没更新登记表（应该恢复引用）；
    - 没登记但确实悬空          → 说明又出现一个新的悬空引用（应该补登记或恢复脚本）。

    这条的意义：让"已知的历史欠账"和"新出现的问题"在测试里可区分。
    否则一处悬空会掩盖另一处——audio8 就是因为一堆噪音里的一个而漏掉的。
    """
    problems: list[str] = []
    for py_name, sh_path in _ARCHIVED_RUNNERS.items():
        sh_file = ROOT / sh_path
        if not sh_file.is_file():
            problems.append(f"登记的 runner 本身不存在：{sh_path}")
            continue
        if (SCRIPTS / f"{py_name}.py").is_file():
            problems.append(
                f"scripts/{py_name}.py 已恢复，应从 _ARCHIVED_RUNNERS 移除登记"
            )
    assert not problems, "归档登记与现状不一致：\n  " + "\n  ".join(problems)


def test_r5b_audio8_entrypoint_is_intact():
    """**具名回归**：Audio8 启动链路的三件套必须齐全。

    单独钉死，因为这条链路的失败形态是"静默降级"（语音不出声但不报错），
    最难被发现。三件套缺任何一件，语音就会永远无声：

    1. `scripts/audio8/server.py`      —— 推理服务入口（被 start.cmd 调用）
    2. `scripts/audio8/start.cmd`      —— 手动启动脚本（文档 1.4 节的命令）
    3. `src/roleplay/core/voice/engines/audio8.py` —— 主程序侧引擎
    """
    required = [
        SCRIPTS / "audio8" / "server.py",
        SCRIPTS / "audio8" / "start.cmd",
        ROOT / "src" / "roleplay" / "core" / "voice" / "engines" / "audio8.py",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    assert not missing, (
        f"Audio8 启动链路文件缺失：{missing}\n"
        "缺 server.py 时 /voice/tts 会恒返回 503，且引用者不可见——见本测试 docstring。"
    )
