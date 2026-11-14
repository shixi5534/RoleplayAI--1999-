"""架构守卫：强制依赖方向，防止重构后的边界再次腐化。

用法：
    python scripts/check_layers.py           # 人类可读报告，有违规时 exit 1
    python scripts/check_layers.py --json    # 机器可读
    python scripts/check_layers.py --warn    # 只报警不阻断（灰度期用）

设计原则：
- 用 AST 静态解析，不 import 目标模块（避免副作用、不需要依赖装好）。
- 规则表可读、可增删；每条规则写明"为什么"。
- **不追求零违规**：重构期用 --warn 跑，违规数只准降不准升（基线见 BASELINE）。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

# 当前已知违规数（**阻断级**）。只准下降。
# 2026-11-14 已清零：原 24 处全部修完（knowledge-no-infra 7 / models-no-upper 1 /
# rag-no-domain 1 / api 级 15 处，最后一批改为行为级检查后归零）。
# 清零后本门禁转为**严格阻断**：任何新增违规立即 exit 1。
# 与之配套的 ADVISORY 规则（api-imports-domain）只提示不阻断——那是合法的
# 接口契约依赖，把它计入阻断会逼出没有消费者的假抽象。
BASELINE = 0


@dataclass(frozen=True)
class Rule:
    name: str
    src_layers: tuple[str, ...]
    dst_layers: tuple[str, ...]
    why: str


# 共享算法层：纯标准库实现（分词/BM25/文本规范化/类型契约）。
# 它们**不含业务规则、不读配置、不碰 IO**，是所有层的合法下游。
# 单独成层而不是塞进 "core"，否则 models 依赖它们会被误判成 models→core 倒置。
SHARED_ALGO = ("roleplay.core.types", "roleplay.core.text_algo", "roleplay.core.text_norm")


def layer_of(mod: str) -> str:
    """模块名 → 逻辑层。顺序敏感：先匹配更具体的。"""
    for shared in SHARED_ALGO:
        if mod == shared or mod.startswith(shared + "."):
            return "types"  # 统一归入最底层，与 types 同等地位
    if mod.startswith("roleplay.models"):
        return "models"
    if mod.startswith("compendium_rag"):
        return "compendium"
    if mod.startswith("roleplay.api"):
        return "api"
    if mod.startswith("roleplay.channels"):
        return "channels"
    if mod.startswith("roleplay.bootstrap"):
        return "bootstrap"
    if mod.startswith("roleplay.core.knowledge"):
        return "knowledge"
    if mod.startswith("roleplay.core.rag"):
        return "rag"
    if mod.startswith("roleplay.core.voice"):
        return "voice"
    if mod.startswith("roleplay.core.llm"):
        return "llm"
    if mod.startswith("roleplay.core"):
        return "core"
    return "root"


# ══════════════ 规则表 ══════════════
# 依赖方向应为：types ← models ← 各域 ← adapters ← bootstrap ← api
RULES: tuple[Rule, ...] = (
    Rule(
        "types-is-pure",
        ("types",),
        (
            "models", "models.chat", "core", "knowledge", "rag",
            "voice", "llm", "api", "channels", "bootstrap",
        ),
        "types.py 必须零依赖（只允许标准库），否则所有域都会被它拖成环",
    ),
    Rule(
        "models-no-upper",
        ("models",),
        ("core", "knowledge", "voice", "llm", "api", "channels", "bootstrap"),
        "数据模型不该依赖业务逻辑与配置：会迫使改业务时连 DTO 一起改",
    ),
    Rule(
        "knowledge-no-infra",
        ("knowledge",),
        ("rag",),
        "域不该依赖基础设施包；检索块类型应来自 core.types",
    ),
    Rule(
        "rag-no-domain",
        ("rag",),
        ("knowledge", "voice"),
        "基础设施不该反向依赖域（当前 chroma_store 借用了 knowledge 的 _BM25）",
    ),
    Rule(
        "voice-no-knowledge",
        ("voice",),
        ("knowledge",),
        "语音域不该读知识库；角色目录应通过 PersonaDirectoryPort",
    ),
    Rule(
        "core-no-api",
        ("core", "knowledge", "voice", "llm", "rag"),
        ("api",),
        "业务层反向依赖 HTTP 层会导致无法脱离 FastAPI 测试",
    ),
    Rule(
        "channels-no-api",
        ("channels",),
        ("api",),
        "渠道层应复用应用用例，而不是复用 HTTP 路由",
    ),
    # 注意：api/deps.py 是**组合根**，它装配域是正当的，故不在此规则内（见 EXEMPT）。
    #
    # 这条规则的**精确含义**是"不要绕过 deps 自己造服务"，而不是"不许 import 域"。
    # API 层引用应用层是六边形架构的正常方向（adapter → application），
    # 真正该禁的是在路由体里 build/new 服务实例——那会让装配点失去唯一性、
    # 产生重复装配与资源泄漏。实测抓到过：/plot-graph/stats 每请求重读 9.7MB 图谱。
    #
    # 因此下面用 `check_api_builds_services` 做**行为级**检查（AST 找函数体内的
    # build_* / XxxService(...) / XxxRegistry(...) 调用），比"import 了域"精确得多。
    # 只 import 类型标注或异常类不算违规——那是接口契约，不是装配。

)


def module_name(path: Path) -> str:
    rel = path.relative_to(SRC).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def resolve_rel(mod: str, level: int, target: str | None) -> str | None:
    if level == 0:
        return target
    pkg = mod.split(".")[:-1]
    up = level - 1
    if up > len(pkg):
        return None
    anchor = pkg[: len(pkg) - up] if up else pkg
    if target:
        anchor = anchor + target.split(".")
    return ".".join(anchor)


def imports_of(path: Path, mod: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []
    out: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append((a.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            base = resolve_rel(mod, node.level, node.module)
            if base:
                out.append((base, node.lineno))
    return out


# ══════════════ 豁免表 ══════════════
# 组合根与兼容层天然要跨层，显式豁免并说明理由（不豁免则规则会逼出假抽象）。
EXEMPT: dict[str, str] = {
    "roleplay.api.deps": "组合根：装配各域服务并注入路由，本就是唯一允许 new 服务的地方",
    "roleplay.core.knowledge.factory": "知识库组合根：按配置装配各检索通道",
    "roleplay.core.rag.base": "兼容 re-export 层：为旧调用方保留原 import 路径",
}


# ══════════════ 建议级规则（只提示，不计入阻断基线）══════════════
# 为什么与 RULES 分开：下面这些是**架构理想**而非**当前缺陷**。
# 把它们计入阻断会让数字绑架决策——为了降数字去造没有消费者的抽象（假解耦），
# 比保留一个合法的依赖更糟。
#
# `api-imports-domain`：API 层 import 应用层的类型标注 / 异常类 / 用例函数，
# 是六边形架构的正常方向（adapter → application）。真正的缺陷是"在路由体里造服务"，
# 已由行为级检查 `api-no-service-construction` 覆盖。
ADVISORY: tuple[Rule, ...] = (
    Rule(
        "api-imports-domain",
        ("api",),
        ("knowledge", "voice"),
        "事实性提示：本文件引用了域内部模块。合法的接口契约依赖，无需处理；"
        "但要警惕它退化成路由体内造服务（那条是阻断项）",
    ),
)


def find_advisory() -> list[dict]:
    """跑建议级规则，产出只提示不计数的条目。"""
    files = sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)
    known = {module_name(p) for p in files}
    out: list[dict] = []
    for path in files:
        mod = module_name(path)
        if mod in EXEMPT:
            continue
        src_layer = layer_of(mod)
        for target, line in imports_of(path, mod):
            hit = target
            while hit and hit not in known:
                hit = hit.rsplit(".", 1)[0] if "." in hit else ""
            probe = hit or target
            dst_layer = layer_of(probe)
            for rule in ADVISORY:
                if src_layer in rule.src_layers and dst_layer in rule.dst_layers:
                    out.append({"rule": rule.name, "file": str(path.relative_to(ROOT)),
                                "line": line, "src_layer": src_layer, "dst_layer": dst_layer})
                    break
    return out


def find_api_service_construction() -> list[dict]:
    """行为级检查：API 路由体内是否自己 build/new 服务实例（绕过 deps）。

    为什么用行为而不是 import 判断：
        API 层 import 应用层是六边形架构的正常方向（adapter → application）。
        只 import 类型标注 / 异常类不是问题。真正的问题是**在请求里造服务**：
        · 每请求重建 → 重复装配、缓存失效、性能塌陷
        · 绕过 deps → app.state 单例失去唯一性，同一进程出现多份状态互相不可见

    实测用例：`/plot-graph/stats` 曾在路由体里 `build_plot_registry(settings)`，
    每次重读 9.7MB 图谱（约 1.2s），面板轮询直接把 CPU 打满。

    识别规则：函数体（含嵌套函数）中出现以下调用即算违规——
        · `build_*` 系列的调用（组合根专用）
        · `XxxService(...)` / `XxxRegistry(...)` / `XxxStore(...)` 直接实例化
    豁免：`Depends(...)` 参数默认值不在函数体内，不触发。
    """
    api_dir = SRC / "roleplay" / "api"
    found: list[dict] = []
    if not api_dir.is_dir():
        return found

    for path in sorted(api_dir.glob("*.py")):
        mod = module_name(path)
        if mod in EXEMPT:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                fn = call.func
                name = ""
                if isinstance(fn, ast.Name):
                    name = fn.id
                elif isinstance(fn, ast.Attribute):
                    name = fn.attr
                if not name:
                    continue
                bad = (
                    name.startswith("build_")
                    or (
                        name.endswith(("Service", "Registry", "Store", "KnowledgeBase"))
                        and name[:1].isupper()
                    )
                )
                if bad:
                    found.append(
                        {
                            "rule": "api-no-service-construction",
                            "why": "路由体内直接造服务会绕过 deps 单例：重复装配 + 资源泄漏 + 性能塌陷",
                            "file": str(path.relative_to(ROOT)),
                            "line": call.lineno,
                            "src": mod,
                            "src_layer": "api",
                            "dst": f"{name}()",
                            "dst_layer": "service-construction",
                            "in_function": node.name,
                        }
                    )
    return found


def find_violations() -> list[dict]:
    files = sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)
    known = {module_name(p) for p in files}
    found: list[dict] = []

    for path in files:
        mod = module_name(path)
        if mod in EXEMPT:
            continue
        src_layer = layer_of(mod)
        for target, line in imports_of(path, mod):
            # 截断到最长的已知模块前缀
            hit = target
            while hit and hit not in known:
                hit = hit.rsplit(".", 1)[0] if "." in hit else ""
            probe = hit or target
            dst_layer = layer_of(probe)
            for rule in RULES:
                if src_layer in rule.src_layers and dst_layer in rule.dst_layers:
                    found.append(
                        {
                            "rule": rule.name,
                            "why": rule.why,
                            "file": str(path.relative_to(ROOT)),
                            "line": line,
                            "src": mod,
                            "src_layer": src_layer,
                            "dst": probe,
                            "dst_layer": dst_layer,
                        }
                    )
                    break
    # 行为级检查：路由体内造服务（比 import 级精确）
    found.extend(find_api_service_construction())
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--warn", action="store_true", help="只报警不阻断")
    args = ap.parse_args()

    violations = find_violations()

    if args.json:
        print(json.dumps({"count": len(violations), "baseline": BASELINE,
                          "violations": violations}, ensure_ascii=False, indent=1))
    else:
        print(f"架构守卫：{len(violations)} 处违规（基线 {BASELINE}）")
        if violations:
            print()
            by_rule: dict[str, list[dict]] = defaultdict(list)
            for v in violations:
                by_rule[v["rule"]].append(v)
            for rule_name, items in sorted(by_rule.items()):
                print(f"[X] {rule_name}  ({len(items)} 处)")
                print(f"  理由：{items[0]['why']}")
                for it in items:
                    print(f"  - {it['file']}:{it['line']}  "
                          f"{it['src_layer']} → {it['dst_layer']}（{it['dst']}）")
                print()

    if not violations:
        print("[OK] 依赖方向全部合规")
        adv = find_advisory()
        if adv:
            print()
            print(f"提示：{len(adv)} 处合法但值得留意的引用（不计入阻断）")
            print("  这些是 API 层引用应用层的接口契约（类型标注 / 异常类 / 用例函数），")
            print("  属六边形架构的正常方向。只有当它们退化成「路由体内造服务」时才阻断。")
        return 0

    if args.warn:
        print(f"[warn 模式] 不阻断。目标：违规数从 {BASELINE} 降到 0。")
        return 0

    if len(violations) > BASELINE:
        print(f"[FAIL] 违规数上升（{len(violations)} > 基线 {BASELINE}），阻断。")
        return 1

    print(f"[通过] 违规数未超过基线 {BASELINE}，但请继续下降。")
    return 0


if __name__ == "__main__":
    sys.exit(main())