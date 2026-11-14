"""一次性耦合分析：AST 建真实依赖图，输出可读报告。

只读源码，不导入目标模块（避免副作用与重依赖）。
用法：.venv/Scripts/python.exe _coupling_audit.py
"""
from __future__ import annotations

import ast
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
OUT = ROOT / "_coupling_audit"


def module_name(path: Path) -> str:
    rel = path.relative_to(SRC).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def pkg_of(mod: str) -> str:
    return mod.rsplit(".", 1)[0] if "." in mod else ""


def resolve_rel(mod: str, level: int, target: str | None) -> str | None:
    """把 `from ..x import y` 解析成绝对模块名。level 是点的个数。"""
    if level == 0:
        return target
    base = mod.split(".")
    # 相对导入的基准是本模块所在包
    pkg = base[:-1]
    up = level - 1
    if up > len(pkg):
        return None
    anchor = pkg[: len(pkg) - up] if up else pkg
    if target:
        anchor = anchor + target.split(".")
    return ".".join(anchor)


def collect_imports(path: Path, mod: str) -> list[tuple[str, str | None, int]]:
    """返回 [(绝对模块, 具体名字或None, 行号)]。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []
    out: list[tuple[str, str | None, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append((a.name, None, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            base = resolve_rel(mod, node.level, node.module)
            if not base:
                continue
            out.append((base, None, node.lineno))
            for a in node.names:
                out.append((f"{base}.{a.name}", a.name, node.lineno))
    return out


def scc_cycles(nodes: set[str], edges: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan 强连通分量；只返回 size>1 的分量（即环）。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on: dict[str, bool] = {}
    stack: list[str] = []
    result: list[list[str]] = []
    counter = [0]

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on[v] = True
        for w in edges.get(v, ()):  # 只看内部节点
            if w not in nodes:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif on.get(w):
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on[w] = False
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                result.append(sorted(comp))

    for n in sorted(nodes):
        if n not in index:
            strong(n)
    return result


def settings_fields() -> set[str]:
    """从 config.py 的 Settings 类体提取字段名。"""
    p = SRC / "roleplay" / "config.py"
    tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    fields: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    fields.add(stmt.target.id)
    return fields


def main() -> None:
    py_files = sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)
    mods = {module_name(p): p for p in py_files}
    node_set = set(mods)

    edges: dict[str, set[str]] = defaultdict(set)
    edge_lines: dict[tuple[str, str], list[int]] = defaultdict(list)
    external: dict[str, set[str]] = defaultdict(set)

    for mod, path in mods.items():
        for target, _name, line in collect_imports(path, mod):
            # 找到实际存在的模块节点（可能是 target 本身或其某个前缀）
            hit = target
            while hit and hit not in node_set:
                hit = hit.rsplit(".", 1)[0] if "." in hit else ""
            if hit and hit != mod:
                edges[mod].add(hit)
                edge_lines[(mod, hit)].append(line)
            elif not hit:
                external[mod].add(target.split(".")[0])

    # ── 规模 ──
    sizes = {}
    for mod, p in mods.items():
        text = p.read_text(encoding="utf-8", errors="replace")
        sizes[mod] = (len(text.splitlines()), len(text.encode("utf-8")))

    # ── fan-in / fan-out ──
    fan_in: dict[str, int] = defaultdict(int)
    for src, dsts in edges.items():
        for d in dsts:
            fan_in[d] += 1
    fan_out = {m: len(edges.get(m, ())) for m in node_set}

    # ── 环 ──
    cycles = scc_cycles(node_set, edges)

    # ── 分层违规 ──
    def layer(m: str) -> str:
        if m.startswith("roleplay.models"):
            return "models"
        if m.startswith("compendium_rag"):
            return "compendium"
        if ".knowledge" in m or m.startswith("roleplay.core.knowledge"):
            return "knowledge"
        if m.startswith("roleplay.core.rag"):
            return "rag"
        if m.startswith("roleplay.core.voice"):
            return "voice"
        if m.startswith("roleplay.api"):
            return "api"
        if m.startswith("roleplay.channels"):
            return "channels"
        if m.startswith("roleplay.core"):
            return "core"
        return "other"

    ALLOWED_UP = {
        "models": {"other"},
    }
    violations = []
    RULES = (
        ("models", {"core", "knowledge", "voice", "api"}, "models 依赖上层"),
        ("knowledge", {"rag"}, "knowledge→rag（域依赖基础设施）"),
        ("rag", {"knowledge"}, "rag→knowledge（基础设施反向依赖域）"),
        ("voice", {"knowledge"}, "voice→knowledge（语音越界读知识库）"),
        ("core", {"api"}, "core→api（业务反向依赖 HTTP 层）"),
        ("models", {"models"}, None),
    )
    for src, dsts in edges.items():
        ls = layer(src)
        for up, targets, why in RULES:
            if ls != up or why is None:
                continue
            hit = sorted(d for d in dsts if layer(d) in targets)
            if hit:
                violations.append((src, hit, ls, targets, why))

    # ── 配置字段消费 ──
    fields = settings_fields()
    cfg_use: dict[str, set[str]] = defaultdict(set)
    cfg_getattr: dict[str, set[str]] = defaultdict(set)
    for mod, p in mods.items():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in fields:
                cfg_use[mod].add(node.attr)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value in fields
            ):
                cfg_getattr[mod].add(node.args[1].value)

    # ── 全局可变状态 / 单例 ──
    globals_found = []
    for mod, p in mods.items():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id.isupper():
                        globals_found.append((mod, t.id, node.lineno))
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id.isupper():
                    globals_found.append((mod, node.target.id, node.lineno))

    # ── 大函数 / 大类 ──
    big_funcs = []
    big_classes = []
    for mod, p in mods.items():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                span = (node.end_lineno or node.lineno) - node.lineno + 1
                if span >= 60:
                    big_funcs.append((mod, node.name, node.lineno, span))
            elif isinstance(node, ast.ClassDef):
                span = (node.end_lineno or node.lineno) - node.lineno + 1
                methods = sum(
                    isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) for s in node.body
                )
                if span >= 300 or methods >= 30:
                    big_classes.append((mod, node.name, node.lineno, span, methods))

    # ── data 路径字面量 ──
    data_lits: dict[str, set[str]] = defaultdict(set)
    for mod, p in mods.items():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value
                if ("data/" in v or v.startswith("./data")) and "/" in v and len(v) < 120:
                    data_lits[mod].add(v)

    # ══════════════ 报告 ══════════════
    lines: list[str] = []
    A = lines.append

    A("# 耦合审计报告（AST 实算）\n")
    A(f"源文件：{len(mods)}　内部依赖边：{sum(len(v) for v in edges.values())}　环：{len(cycles)}\n")

    A("## 1. Fan-in Top 25（被依赖最多 = 改动影响面最大）\n")
    A("| 被依赖 | 次数 | 行数 | 字节 |")
    A("|---|---|---|---|")
    for m, c in sorted(fan_in.items(), key=lambda kv: -kv[1])[:25]:
        ln, by = sizes.get(m, (0, 0))
        A(f"| `{m}` | {c} | {ln} | {by} |")

    A("\n## 2. Fan-out Top 20（依赖别人最多 = 最脆）\n")
    A("| 模块 | 出边 | 行数 |")
    A("|---|---|---|")
    for m, c in sorted(fan_out.items(), key=lambda kv: -kv[1])[:20]:
        A(f"| `{m}` | {c} | {sizes.get(m, (0,))[0]} |")

    A("\n## 3. 循环依赖\n")
    if not cycles:
        A("未发现（节点级）\n")
    for cyc in cycles:
        A(f"- {' ↔ '.join('`%s`' % c for c in cyc)}")

    A("\n## 4. 分层违规\n")
    if not violations:
        A("未发现\n")
    for src, dsts, ls, ld, why in violations:
        A(f"- `{src}` ({ls}) → {', '.join('`%s`' % d for d in sorted(dsts))} ({ld})　【{why}】")

    A("\n## 5. 配置字段消费面（谁读了哪些 settings 字段）\n")
    A("| 模块 | 直接读 | getattr 读 |")
    A("|---|---|---|")
    for m in sorted(set(cfg_use) | set(cfg_getattr), key=lambda x: -(len(cfg_use[x]) + len(cfg_getattr[x])))[:25]:
        A(f"| `{m}` | {len(cfg_use[m])} | {len(cfg_getattr[m])} |")
    A(f"\n合计被读字段（去重）：{len(set().union(*cfg_use.values()) | set().union(*cfg_getattr.values()))} / 定义 {len(fields)}")

    A("\n## 6. 大函数（≥60 行）\n")
    A("| 模块 | 函数 | 起始行 | 行数 |")
    A("|---|---|---|---|")
    for mod, name, ln, span in sorted(big_funcs, key=lambda x: -x[3])[:25]:
        A(f"| `{mod}` | `{name}` | {ln} | {span} |")

    A("\n## 7. 大类（≥300 行 或 ≥30 方法）\n")
    A("| 模块 | 类 | 起始行 | 行数 | 方法数 |")
    A("|---|---|---|---|---|")
    for mod, name, ln, span, methods in sorted(big_classes, key=lambda x: -x[3]):
        A(f"| `{mod}` | `{name}` | {ln} | {span} | {methods} |")

    A("\n## 8. 模块级大写全局（可变状态嫌疑）\n")
    for mod, name, ln in globals_found:
        if name.startswith("_"):
            continue
        A(f"- `{mod}` : {name} @ {ln}")

    A("\n## 9. data/ 路径字面量（数据契约散布点）\n")
    for mod in sorted(data_lits, key=lambda m: -len(data_lits[m]))[:20]:
        A(f"- `{mod}`: {', '.join(sorted(data_lits[mod])[:6])}")

    A("\n## 10. 外部依赖（第三方包，按模块计）\n")
    ext_count: dict[str, int] = defaultdict(int)
    for mod, exts in external.items():
        for e in exts:
            ext_count[e] += 1
    for e, c in sorted(ext_count.items(), key=lambda kv: -kv[1])[:30]:
        A(f"- `{e}`: {c} 个模块")

    report = "\n".join(lines)
    OUT.with_suffix(".md").write_text(report, encoding="utf-8")

    # 机器可读
    json.dump(
        {
            "fan_in": dict(fan_in),
            "fan_out": fan_out,
            "edges": {k: sorted(v) for k, v in edges.items()},
            "cycles": cycles,
            "sizes": sizes,
            "cfg_use": {k: sorted(v) for k, v in cfg_use.items()},
            "cfg_getattr": {k: sorted(v) for k, v in cfg_getattr.items()},
            "big_funcs": big_funcs,
            "big_classes": big_classes,
            "data_lits": {k: sorted(v) for k, v in data_lits.items()},
            "external": {k: sorted(v) for k, v in external.items()},
            "fields": sorted(fields),
        },
        (OUT.with_suffix(".json")).open("w", encoding="utf-8"),
        ensure_ascii=False,
        indent=1,
    )
    print(report[:12000])
    print(f"\n[written] {OUT.with_suffix('.md')}")
    print(f"[written] {OUT.with_suffix('.json')}")


if __name__ == "__main__":
    sys.exit(main())