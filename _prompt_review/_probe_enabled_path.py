"""端到端验证「开启图 RAG」后的真实链路（不改任何生产默认值）。

跑的是真正会跑的路径：
  CompendiumRegistry.get() → role_names_from_card(卡) → searcher.retrieve()
  → persona_prompt.build_cmprag_context() → 块头用卡里的 header_templates["cmprag"]

对比项：开关关（默认）时提示词里没有任何 cmprag 痕迹；开启后出现块头 + 在场块。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.core.knowledge.compendium_adapter import (  # noqa: E402
    CompendiumRegistry,
    role_names_from_card,
)
from roleplay.core.persona_prompt import (  # noqa: E402
    build_cmprag_context,
    build_roleplay_prompt,
)
from roleplay.models.character import CharacterCard  # noqa: E402

CARD = json.loads((ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text("utf-8"))
card = CharacterCard.model_validate(CARD)
names = role_names_from_card(card)
print("role_names:", sorted(names))

reg = CompendiumRegistry(str(ROOT / "data" / "compendium_rag"))
searcher = reg.get()
print("registry:", reg.peek())
assert searcher is not None, "图 RAG 知识库未能加载"

QUERIES = [
    "77号公路那天到底发生了什么？",
    "康斯坦丁对你来说是什么人？",
    "推荐个电影呗",
    "苹果手机怎么充电",
]
for q in QUERIES:
    chunks = searcher.retrieve(q, names)
    block = build_cmprag_context(chunks, header=CARD["prompt_config"]["header_templates"]["cmprag"])
    print(f"\n=== {q}")
    print(f"  chunks={len(chunks)} scores={[c.score for c in chunks]} "
          f"grades={[c.metadata.get('grade') for c in chunks]}")
    print(f"  block_len={len(block)} 开头={block[:20]!r}" if block else "  block=<空：门控关门>")

# 关 / 开 两种提示词对照
q = QUERIES[0]
cmp_chunks = searcher.retrieve(q, names)
off = build_roleplay_prompt(card_json=None, fallback_prompt=None, default_card=None,
                            message=q, card=card, chunks=[])
on = build_roleplay_prompt(card_json=None, fallback_prompt=None, default_card=None,
                           message=q, card=card, chunks=[], cmprag_chunks=cmp_chunks)
print("\n关 prompt_len =", len(off))
print("开 prompt_len =", len(on), "  差值 =", len(on) - len(off))
print("关含块头 =", "你亲历过的场景" in off)
print("开含块头 =", "你亲历过的场景" in on)
print("开含亲历标签 =", "（亲历场景" in on)
assert "你亲历过的场景" not in off and "（亲历场景" not in off
assert "你亲历过的场景" in on and "（亲历场景" in on
print("\n[OK] 开关关=零注入；开关开=注入且带块头与来源标签")
