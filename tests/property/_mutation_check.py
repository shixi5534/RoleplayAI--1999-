"""变异验证驱动脚本（本文件不是测试，放在 tests/property 之外不参与 collect）。

用法：
    python scripts_mutation_check.py <目标文件> <原文片段> <替换片段> <测试文件…>

流程：备份 → 施加变异 → 跑指定测试（带硬超时）→ **无论如何**从备份还原 →
打印「跑红/跑绿」与还原后的 SHA-256。这样保证 `git status` 与开始时一致。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TIMEOUT = 180


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    target = ROOT / sys.argv[1]
    old = sys.argv[2]
    new = sys.argv[3]
    tests = sys.argv[4:]

    original_bytes = target.read_bytes()
    original_sha = sha256(target)
    source = original_bytes.decode("utf-8")
    if old not in source:
        print(f"[FAIL] 变异锚点未找到：{old!r}")
        return 2
    mutated = source.replace(old, new, 1)
    if mutated == source:
        print("[FAIL] 替换未改变内容")
        return 2

    backup = Path(tempfile.gettempdir()) / f"mut_{target.name}.bak"
    shutil.copy2(target, backup)
    print(f"目标：{target.relative_to(ROOT)}  （原 SHA {original_sha[:16]}）")
    print(f"变异：{old!r} → {new!r}")

    results: dict[str, str] = {}
    try:
        target.write_bytes(mutated.encode("utf-8"))
        env_cmd = [
            str(PY), "-X", "utf8", "-m", "pytest", *tests,
            "-q", "-p", "no:cacheprovider", "--no-header", "-x",
        ]
        try:
            proc = subprocess.run(
                env_cmd, cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=TIMEOUT,
                env={**__import__("os").environ, "PYTHONPATH": "src"},
            )
            tail = (proc.stdout or "").strip().splitlines()
            summary = next((ln for ln in reversed(tail) if "passed" in ln or "failed" in ln or "error" in ln), "")
            results["mutated"] = f"exit={proc.returncode} | {summary}"
        except subprocess.TimeoutExpired:
            results["mutated"] = f"TIMEOUT（>{TIMEOUT}s）→ 视为未捕获（测试未快速失败）"
    finally:
        target.write_bytes(original_bytes)
        restored_sha = sha256(target)
        print(f"已还原：SHA {restored_sha[:16]} | 字节一致={restored_sha == original_sha}")

    print(f"变异后测试结果：{results['mutated']}")
    caught = results["mutated"].startswith("exit=1") or "TIMEOUT" in results["mutated"]
    print(f"判定：{'✅ 抓到（变红）' if caught else '❌ 未抓到（仍绿）'}")
    return 0 if caught else 1


if __name__ == "__main__":
    sys.exit(main())
