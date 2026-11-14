# -*- coding: utf-8 -*-
"""复算前后逐字段对比：除了新加的 exposure 与时间戳，**不许有任何已测值移动**。

动机（rules 文档 §6.5）：改计算器时最容易出的事故不是算错，而是「顺手把别的数带跑了」。
所以这里不用肉眼看 diff，而是把两棵 JSON 树做递归路径对比，
把每条差异归成四类：added_exposure / timestamp / **kappa 收口** / **UNEXPLAINED**。
UNEXPLAINED 非空即失败，并打印出路径与前后值。

**kappa 收口那一类为什么允许**：本脚本比的是「同一份快照 vs 现在的产物」。当初写它的时候
人工 κ 还没落标，读数里那三格（gate / sub_criteria / sub_details.kappa）必然是「未达成」；
κ 凭证一落库、读数按规矩重算，这三格就会动 —— 这是**合法的输入变更**，不是「顺手把别的数带跑了」。
但它不能是一张空白支票：只在路径恰是这三格、方向对（未达成 → 达成）、
且**现值自己点名的 κ 凭证确实在册并且 `gate_pass: true`** 时才认。其余一律仍算 UNEXPLAINED。

**快照从哪来**：过去这个基线是手工放在 `%TEMP%\\expo_before` 的一次性副本，仓库里没有任何
脚本负责生成它 —— 于是它必然停留在某次复算之前，把后来的合法变更全报成未解释。
现在本脚本自己会拍：`python scripts/cbi_exposure_delta_check.py --snapshot [目录]`
在**复算之前**跑，得到的目录就是之后要比的基线。
"""
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

# Windows 控制台常见 cp936：产物落盘后才抛 UnicodeEncodeError 最难查（写了一半、退出码非零）。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

ROOT = Path(__file__).resolve().parents[1]
NEW = ROOT / "data" / "compendium_rag" / "reports"
# 默认目录走 Windows 临时目录：`/tmp` 在 Git Bash 与原生 python 里不是同一个地方，
# 写死会把「找不到快照」伪装成「没有差异」。
DEFAULT_OLD = Path(tempfile.gettempdir()) / "expo_before"

TS_KEYS = {"generated_at", "updated_at", "timestamp", "ran_at", "wall_clock"}
FILES = ["cbi_result.json", "cbi_result_full.json",
         "cbi_result_v2instrument.json", "cbi_result_v2instrument_v2_r2.json"]
# 时间戳的识别走「形状」而不是手写字段名清单：清单漏一个 `done_at` 就把一次正常复算
# 报成「已测值移动」，而反过来把真数值当成时间戳放过更糟。
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")

# kappa 收口只可能动这三格（见 cbi_calculator.py 的 sub_criteria / gate 组装）。
KAPPA_PATHS = {".gate", ".sub_criteria.人工抽检 kappa>=0.80", ".sub_details.kappa"}
# 读数在 sub_details.kappa 里**自报**它读的是哪份凭证；拿这个名字回仓库核对。
KAPPA_ARTIFACT = re.compile(r"(cbi_spotcheck_kappa_[A-Za-z0-9_]+\.json)")
KAPPA_DONE = "发布"


def parse_args(argv):
    """`--snapshot [目录]` ⇒ 拍基线；否则 `[目录]` ⇒ 与基线比对。"""
    snapshot = "--snapshot" in argv
    rest = [a for a in argv if a != "--snapshot"]
    return snapshot, (Path(rest[0]) if rest else DEFAULT_OLD)


def kappa_artifact_ok(name: str) -> bool:
    """凭证在册、能读、且自己报 `gate_pass: true` ⇒ 这一格的变化有凭证背书。"""
    p = NEW / name
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False
    return d.get("gate_pass") is True


def is_kappa_closure(path, a, b, new_reading):
    """合法 κ 收口：路径恰是那三格 + 方向对 + 现值点名的凭证在册且为 true。"""
    if path not in KAPPA_PATHS:
        return False
    if path == ".gate":
        # 只认「未达成 → 发布」这个方向；掉出发布是回归，不许豁免。
        if b != KAPPA_DONE or a == b:
            return False
    elif path == ".sub_criteria.人工抽检 kappa>=0.80":
        if not (a is False and b is True):
            return False
    else:  # .sub_details.kappa
        if not (isinstance(a, str) and isinstance(b, str)):
            return False
        named = set(KAPPA_ARTIFACT.findall(b))
        if not named:
            return False
        if not all(kappa_artifact_ok(n) for n in named):
            return False
    # 任一格要认，都得有现值自己点名（或该列对应的）凭证在册且 true。
    named = set(KAPPA_ARTIFACT.findall(json.dumps(new_reading, ensure_ascii=False)))
    return bool(named) and all(kappa_artifact_ok(n) for n in named)


def is_ts_move(path, a, b):
    leaf = path.rsplit(".", 1)[-1]
    return (leaf in TS_KEYS or leaf.endswith("_at") or leaf.endswith("At")) \
        and isinstance(a, str) and isinstance(b, str) \
        and bool(ISO.match(a)) and bool(ISO.match(b))


def walk(old, new, path, diffs):
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new)):
            p = f"{path}.{k}"
            if k not in old:
                diffs.setdefault("added", []).append((p, None, new[k]))
            elif k not in new:
                diffs.setdefault("removed", []).append((p, old[k], None))
            else:
                walk(old[k], new[k], p, diffs)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            diffs.setdefault("len", []).append((path, len(old), len(new)))
        for i, (a, b) in enumerate(zip(old, new)):
            walk(a, b, f"{path}[{i}]", diffs)
    elif old != new:
        diffs.setdefault("value", []).append((path, old, new))


snapshot_mode, OLD = parse_args(sys.argv[1:])

if snapshot_mode:
    OLD.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in FILES:
        src = NEW / f
        if not src.exists():
            continue
        shutil.copyfile(src, OLD / f)
        n += 1
    print(f"[快照] 已把 {n}/{len(FILES)} 份读数拍进 {OLD}")
    print("       下次复算后跑 `python scripts/cbi_exposure_delta_check.py` 即与它比对。")
    sys.exit(0 if n == len(FILES) else 1)

ok = True
n_compared = 0
if not OLD.is_dir():
    print(f"[FAIL] 快照目录不存在：{OLD}\n       复算前的读数没留住 ⇒ 本次无从证明「只有 exposure 变了」\n"
          f"       复算前先拍一份：`python scripts/cbi_exposure_delta_check.py --snapshot`")
    sys.exit(1)
for f in FILES:
    op, np_ = OLD / f, NEW / f
    if not (op.exists() and np_.exists()):
        print(f"[FAIL] 缺文件 {f}（快照={op.exists()} 现值={np_.exists()}）——跳过一项就等于给它开了免检")
        ok = False
        continue
    n_compared += 1
    diffs = {}
    new_reading = json.loads(np_.read_text(encoding="utf-8"))
    walk(json.loads(op.read_text(encoding="utf-8")), new_reading, "", diffs)
    added = [d for d in diffs.get("added", [])]
    value = [d for d in diffs.get("value", [])]
    # 时间戳移动是允许的：字段名像时间戳，且前后值都是 ISO 时间串
    ts_moved = [d for d in value if is_ts_move(d[0], d[1], d[2])]
    kappa_moved = [d for d in value
                   if not is_ts_move(d[0], d[1], d[2])
                   and is_kappa_closure(d[0], d[1], d[2], new_reading)]
    unexplained = [d for d in value
                   if not is_ts_move(d[0], d[1], d[2])
                   and not is_kappa_closure(d[0], d[1], d[2], new_reading)]
    other = {k: v for k, v in diffs.items() if k not in ("added", "value")}
    only_exposure = all(".exposure" in p or p.endswith(".exposure") for p, _, _ in added)
    print(f"[{f}] 新增 {len(added)} 条（全在 exposure 内={only_exposure}）"
          f" / 时间戳移动 {len(ts_moved)} / κ 收口 {len(kappa_moved)}"
          f" / **未解释变动 {len(unexplained)}**"
          f" / 结构差异 {len(other)}")
    for p, a, b in added[:3]:
        print(f"    + {p}")
    for p, a, b in ts_moved:
        print(f"    ~ 时间戳豁免 {p}: {a} -> {b}")
    for p, a, b in kappa_moved:
        print(f"    = κ 收口豁免 {p}（凭证在册且 gate_pass=true）")
    for p, a, b in unexplained[:8]:
        print(f"    !! {p}: {a!r} -> {b!r}")
        ok = False
    for k, v in other.items():
        print(f"    ?? {k}: {v[:3]}")
        ok = False
    if not only_exposure and added:
        for p, _, _ in added:
            if ".exposure" not in p:
                print(f"    ?? 非 exposure 的新增字段 {p}")
        ok = False

# 反空转：如果 exposure 根本没落进产物，上面「新增全在 exposure 内」会退化成真·空。
n_expo = 0
for f in FILES:
    p = NEW / f
    if not p.exists():
        continue
    blob = json.dumps(json.loads(p.read_text(encoding="utf-8")))
    n_expo += blob.count('"n_gold_in_top6"')
print(f"[对比] 实际比对 {n_compared}/{len(FILES)} 份读数；产物里 exposure 块 {n_expo} 处"
      f"（期望 ≥{len(FILES)}：每份至少一个口径一块）")
if n_expo < len(FILES):
    print("    !! exposure 块没写进产物 ⇒ 本检查在空转")
    ok = False

print("[PASS] 复算只加了 exposure（+ 合法 κ 收口），没有任何已测值移动"
      if ok else "[FAIL] 见上面 !! 行")
sys.exit(0 if ok else 1)
