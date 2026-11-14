"""第二轮：配置字段归属、外部消费方（脚本/测试/前端）、全局状态、重复文件。"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
AUDIT = json.loads((ROOT / "_coupling_audit.json").read_text(encoding="utf-8"))
FIELDS = set(AUDIT["fields"])

lines: list[str] = []
A = lines.append


def py_files(d: Path) -> list[Path]:
    return sorted(p for p in d.rglob("*.py") if "__pycache__" not in p.parts)


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


# ── A. models → config 检查 ──
A("# 涉及面补充审计（第二轮）\n")
A("## A. models 层越界细节\n")
for p in py_files(SRC / "roleplay" / "models"):
    text = read(p)
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.strip()
        if s.startswith(("from ..", "import ")) and ("core" in s or "config" in s):
            A(f"- `{p.relative_to(SRC)}`:{i}　`{s}`")

# ── B. 配置字段归属：谁读、几个人读 ──
readers: dict[str, set[str]] = defaultdict(set)
for mod, fields in AUDIT["cfg_use"].items():
    for f in fields:
        readers[f].add(mod)
for mod, fields in AUDIT["cfg_getattr"].items():
    for f in fields:
        readers[f].add(mod)

exclusive = {f: next(iter(rs)) for f, rs in readers.items() if len(rs) == 1}
shared3 = {f: rs for f, rs in readers.items() if len(rs) >= 4}
unread = FIELDS - set(readers)

A(f"\n## B. 配置字段归属分布（共定义 {len(FIELDS)}，被读 {len(readers)}）\n")
A(f"- **只有 1 个模块读**：{len(exclusive)} 个 → 可下放为模块私有配置")
A(f"- **≥4 个模块读**：{len(shared3)} 个 → 真正的全局配置")
A(f"- **无人读**：{len(unread)} 个 → 死配置嫌疑\n")
A("### B1 真·全局（≥6 个模块读）\n")
A("| 字段 | 读者数 |")
A("|---|---|")
for f, rs in sorted(readers.items(), key=lambda kv: -len(kv[1])):
    if len(rs) >= 6:
        A(f"| `{f}` | {len(rs)} |")
A("\n### B2 单一模块独占（下放候选，按模块聚合）\n")
by_mod: dict[str, list[str]] = defaultdict(list)
for f, m in exclusive.items():
    by_mod[m].append(f)
for m, fs in sorted(by_mod.items(), key=lambda kv: -len(kv[1]))[:14]:
    A(f"- `{m}`：{len(fs)} 个 → {', '.join(sorted(fs)[:8])}{' …' if len(fs) > 8 else ''}")
A("\n### B3 无人读（疑似死配置）\n")
A(", ".join("`%s`" % f for f in sorted(unread)))

# ── C. 脚本对 src 的依赖 ──
scripts = py_files(ROOT / "scripts")
script_imports: dict[str, set[str]] = defaultdict(set)
script_cli_entry = 0
for p in scripts:
    try:
        tree = ast.parse(read(p))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in {"roleplay", "compendium_rag"}:
                script_imports[node.module].add(p.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in {"roleplay", "compendium_rag"}:
                    script_imports[a.name].add(p.name)
    if "__main__" in read(p):
        script_cli_entry += 1

A(f"\n## C. scripts/ 对源码的依赖（{len(scripts)} 个脚本，{script_cli_entry} 个可直接运行）\n")
A("| 被脚本 import 的模块 | 脚本数 |")
A("|---|---|")
for m, ss in sorted(script_imports.items(), key=lambda kv: -len(kv[1]))[:20]:
    A(f"| `{m}` | {len(ss)} |")
A(f"\n合计：{len(set().union(*script_imports.values()))} 个脚本 import 了源码（其余是独立分析脚本）")

# ── D. 测试覆盖映射 ──
tests = py_files(ROOT / "tests")
test_targets: dict[str, set[str]] = defaultdict(set)
untested: list[str] = []
for p in tests:
    try:
        tree = ast.parse(read(p))
    except SyntaxError:
        continue
    hit = False
    for node in ast.walk(tree):
        m = None
        if isinstance(node, ast.ImportFrom) and node.module:
            m = node.module
        elif isinstance(node, ast.Import):
            m = node.names[0].name if node.names else None
        if m and m.split(".")[0] in {"roleplay", "compendium_rag"}:
            test_targets[m].add(p.name)
            hit = True
    if not hit:
        untested.append(p.name)

all_mods = set(AUDIT["fan_in"]) | set(AUDIT["fan_out"])
tested_mods = {m for m in test_targets}
A(f"\n## D. 测试覆盖映射（{len(tests)} 个测试文件）\n")
A(f"- 被测试文件 import 的源码模块：{len(tested_mods)} / {len(all_mods)}")
not_tested = sorted(m for m in all_mods if m not in tested_mods)
A(f"- **零直接测试的模块：{len(not_tested)} 个**\n")
A("| 零测试模块 | 行数 |")
A("|---|---|")
for m in not_tested:
    A(f"| `{m}` | {AUDIT['sizes'].get(m, [0])[0]} |")
A(f"\n未 import 任何源码的测试文件：{len(untested)} 个")

# ── E. 全局单例 / app.state ──
A("\n## E. 进程级状态（app.state / 单例 / lru_cache）\n")
for p in py_files(SRC):
    text = read(p)
    rel = p.relative_to(SRC)
    for i, ln in enumerate(text.splitlines(), 1):
        if "lru_cache" in ln or "app.state" in ln or "_GLOBAL" in ln or "global " in ln.strip()[:8]:
            A(f"- `{rel}`:{i}　`{ln.strip()[:110]}`")

# ── F. 重复文件（内容相同但路径不同）──
A("\n## F. 字节级重复文件\n")
by_hash: dict[str, list[str]] = defaultdict(list)
for p in py_files(SRC):
    by_hash[hashlib.sha256(p.read_bytes()).hexdigest()].append(str(p.relative_to(SRC)))
for h, ps in by_hash.items():
    if len(ps) > 1:
        A(f"- `{h[:12]}`: {', '.join('`%s`' % x for x in ps)}")

# ── G. 同名模块（职责重叠嫌疑）──
A("\n## G. 同名模块（跨包职责重叠）\n")
by_name: dict[str, list[str]] = defaultdict(list)
for p in py_files(SRC):
    by_name[p.stem].append(str(p.relative_to(SRC)))
for name, ps in sorted(by_name.items()):
    if len(ps) > 1:
        A(f"- `{name}.py`：{', '.join('`%s`' % x for x in ps)}")

report = "\n".join(lines)
(ROOT / "_coupling_audit2.md").write_text(report, encoding="utf-8")
print("OK", len(report))