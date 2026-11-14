# -*- coding: utf-8 -*-
"""Dump 阿尔卡纳 evidence from canon compendium files."""
import sys, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent
CANON = ROOT / "data" / "lore" / "wu_ming_zhe" / "canon_zh"


def units(path):
    txt = path.read_text(encoding="utf-8")
    unit = None
    buf = []
    for ln in txt.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            if buf:
                yield unit, buf
            unit = s[3:].strip()
            buf = []
        else:
            buf.append(s)
    if buf:
        yield unit, buf


def main():
    mode = sys.argv[1]
    if mode == "units":
        for f in sorted(CANON.glob("*.compendium.md")):
            for unit, buf in units(f):
                n = sum(1 for s in buf if "阿尔卡纳" in s)
                if n:
                    print(f"{n:5d}  {f.name} :: {unit}")
    elif mode == "dump":
        f = CANON / sys.argv[2]
        want = sys.argv[3] if len(sys.argv) > 3 else ""
        for unit, buf in units(f):
            if want and want not in (unit or ""):
                continue
            print(f"\n===== {unit} =====")
            for s in buf:
                if s:
                    print(s)


if __name__ == "__main__":
    main()
