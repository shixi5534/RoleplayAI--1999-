import json
d=json.load(open("data/characters/wu_ming_zhe.json",encoding="utf-8"))
for k in ("personality","behavior_rules","tone","post_history_instructions","core_anchors"):
    v=d[k]
    print(f"== {k} ({len(v)}) ==")
    print(v[:400])
    print()
print("character_book entry0:", d["character_book"]["entries"][0]["content"][:200])
print("entity_aliases:", json.dumps(d["entity_aliases"],ensure_ascii=False))
print("knowledge_scope:", d["knowledge_scope"])
print("headers:", list(d["prompt_config"]["header_templates"]))
print("cmprag len:", len(d["prompt_config"]["header_templates"]["cmprag"]))
for r in d["behavior_rules_structured"]:
    print(r["id"], "->", r["condition"]["pattern"])
