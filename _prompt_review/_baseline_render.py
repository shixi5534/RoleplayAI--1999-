# -*- coding: utf-8 -*-
"""批 2 验收：渲染基线快照。

覆盖 build_roleplay_prompt / build_roleplay_messages 的多组入参（含
plot_chunks / graph_chunks / profile_chunks / 情绪 / 轮次 / 压缩开关），
把每个 case 的渲染结果按名字写进 JSON，用于改造前后逐字节比对。

用法：
    python _prompt_review/_baseline_render.py --out _prompt_review/_render_基线.json
    python _prompt_review/_baseline_render.py --cmp _prompt_review/_render_基线.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages,
    build_roleplay_prompt,
)
from roleplay.core.rag.base import RetrievedChunk  # noqa: E402

CARD = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(encoding="utf-8")

RAG = [
    RetrievedChunk(text="用户喜欢喝黑咖啡，不加糖。", score=0.81,
                   metadata={"namespace": "events", "title": "偏好"}),
    RetrievedChunk(text="用户上周提过在写一部小说。", score=0.42,
                   metadata={"namespace": "events", "title": "近事"}),
]
PROFILE = [
    RetrievedChunk(text="称呼：先生；语气：克制", score=0.9,
                   metadata={"namespace": "profile", "section": "基础"}),
]
PLOT = [
    RetrievedChunk(text="他在雨里站了很久，最后什么也没说。", score=0.8,
                   metadata={"namespace": "plot_graph", "via": "plot_graph",
                             "section": "他者的悲哀", "edge": "同行"}),
]
GRAPH = [
    RetrievedChunk(text="槲寄生与她同属一个组织。", score=0.75,
                   metadata={"namespace": "graph_lore", "via": "graph", "edge": "同属"}),
]
MESSAGE = "77号公路那天到底发生了什么？"

CASES = {
    "plain_no_chunks": dict(chunks=None),
    "rag_only": dict(chunks=RAG),
    "rag_profile": dict(chunks=RAG, profile_chunks=PROFILE),
    "rag_plot_graph": dict(chunks=RAG, profile_chunks=PROFILE,
                           plot_chunks=PLOT, graph_chunks=GRAPH),
    "plot_only": dict(plot_chunks=PLOT),
    "graph_only": dict(graph_chunks=GRAPH),
    "emotion_fear": dict(chunks=RAG, emotion="恐惧", turn_count=7),
    "turn_25": dict(chunks=RAG, turn_count=25),
}


def render_all() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for name, kw in CASES.items():
        prompt = build_roleplay_prompt(
            card_json=CARD, fallback_prompt=None, default_card=None,
            message=MESSAGE, **kw,
        )
        layers = build_roleplay_messages(
            card_json=CARD, fallback_prompt=None, default_card=None,
            message=MESSAGE, **kw,
        )
        out[name] = {
            "prompt": prompt,
            "system_blocks": "\n\u0000\n".join(layers.system_blocks),
            "user_prefix": layers.user_prefix,
        }
    return out


def digest(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--cmp")
    args = ap.parse_args()

    cur = render_all()
    if args.out:
        Path(args.out).write_text(
            json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写基线：{args.out}")
        for name, parts in cur.items():
            print(f"  {name:18s} prompt={digest(parts['prompt'])} "
                  f"sys={digest(parts['system_blocks'])} "
                  f"user={digest(parts['user_prefix'])} "
                  f"len={len(parts['prompt'])}")
        return 0

    if args.cmp:
        base = json.loads(Path(args.cmp).read_text(encoding="utf-8"))
        bad = 0
        names = sorted(set(base) | set(cur))
        for name in names:
            b = base.get(name)
            c = cur.get(name)
            if b is None or c is None:
                print(f"  [缺] {name}")
                bad += 1
                continue
            diffs = [k for k in ("prompt", "system_blocks", "user_prefix")
                     if b[k] != c[k]]
            if diffs:
                bad += 1
                print(f"  [DIFF] {name}: {diffs}")
                for k in diffs:
                    print(f"      base {digest(b[k])} len={len(b[k])}")
                    print(f"      curr {digest(c[k])} len={len(c[k])}")
            else:
                print(f"  [OK]   {name} prompt={digest(c['prompt'])}")
        print(f"\n{'全部逐字节一致' if bad == 0 else f'{bad} 个 case 不一致'}")
        return 1 if bad else 0
    print("需要 --out 或 --cmp")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
