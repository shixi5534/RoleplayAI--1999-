# -*- coding: utf-8 -*-
"""把 1,538 块新缓存（hy4flash-free / deepseek-v4.1-flash 的原始输出）批量结构化成
compendium_rag 现有 normalize() 能吃的规范 raw 形态：

  entities: [{"name","type","aliases","desc"}]
  relations: [{"src","relation","dst","evidence","confidence"}]

原始输出里模型自定义的 schema 变体（subject/predicate/object、主体/客体/谓词、
id 端点 E1、relationships 键、entities 为 dict 分组、裸三元组、字符串关系…）
在脚本层一次性归并 —— 不动 normalize()、不动已有 3,734 块 kimi 缓存。

用法：
  .venv/Scripts/python.exe tmp_upstream/struct_new_cache.py            # 干跑
  .venv/Scripts/python.exe tmp_upstream/struct_new_cache.py --apply    # 备份+写盘
"""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from compendium_rag import pipeline as P  # noqa: E402
from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.extract import (  # noqa: E402
    ExtractionCache, PROMPT_VERSION, cache_key, normalize,
)
from compendium_rag.corpus import is_generic_speaker  # noqa: E402

NEW_MODELS = ("cn:hy4flash-free", "cn:deepseek-v4.1-flash")
BACKUP = ROOT / "backups" / "compendium_cache_new_pre_struct_20261221"
REPORT = ROOT / "tmp_upstream" / "struct_report.json"

# 模型自造的结构性/元数据类型（篇目/章节/场景编号…）——不是图谱实体
NOISE_TYPE_HINTS = ("篇目", "章节", "场景", "分类", "作品", "标题", "目录", "编号",
                    "part", "chapter", "scene", "category", "section")
# 结构性名字：篇目名带书名号、Part N、序章x-x 之类
import re  # noqa: E402

RE_STRUCT_NAME = re.compile(
    r"^(?:Part\s*\d|第[0-9一二三四五六七八九十]+[部分章节篇]|序章|【标题卡】|[0-9]+(\.[0-9]+){1,3}$)")

# 实体名取值键（优先级）
NAME_KEYS = ("name", "名称", "名字", "entity_name", "实体名", "实体名称", "entity", "text")
TYPE_KEYS = ("type", "类型", "entity_type", "实体类型", "实体类别", "types", "category", "类别", "种类", "subtype")
ALIAS_KEYS = ("aliases", "别名", "别称", "又名", "alias")
DESC_KEYS = ("desc", "description", "描述", "说明", "desc_text", "简介")

# 关系端点
SRC_KEYS = ("src", "subject", "source", "from", "主体", "头实体", "主语", "head",
            "subject_name", "subject_id", "entity1", "head_entity")
DST_KEYS = ("dst", "object", "target", "to", "客体", "尾实体", "宾语", "tail",
            "object_name", "object_id", "entity2", "tail_entity", "客体ID")
PRED_KEYS = ("relation", "predicate", "谓词", "谓语", "关系", "relation_type",
             "label", "predicate_text", "关系类型", "type", "类型")
EVID_KEYS = ("evidence", "证据", "依据", "quote", "description", "说明", "desc",
             "原文", "context", "note", "details", "reason", "detail", "描述")


def _s(v) -> str:
    """值 → 字符串（list 取第一个非空）。"""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        for x in v:
            if isinstance(x, str) and x.strip():
                return x.strip()
    return ""


def _first(d: dict, keys) -> str:
    for k in keys:
        if k in d:
            s = _s(d.get(k))
            if s:
                return s
    return ""


def _ent_dicts(raw: dict) -> list[dict]:
    """把 entities 的各种形态拉平成 dict 列表（不丢信息）。"""
    e = raw.get("entities")
    out: list[dict] = []
    if isinstance(e, list):
        for it in e:
            if isinstance(it, dict):
                out.append(dict(it))
            elif isinstance(it, str) and it.strip():
                out.append({"name": it.strip()})
    elif isinstance(e, dict):
        # 形态 A: {name: {"type": ..., "aliases": [...]}}  —— 键就是名字
        # 形态 B: {类型名: [ {name,...}, ... ]} 或 {类型名: ["名字",...]}
        for k, v in e.items():
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, dict):
                        d = dict(it)
                        d.setdefault("__group__", k)
                        out.append(d)
                    elif isinstance(it, str) and it.strip():
                        out.append({"name": it.strip(), "__group__": k})
            elif isinstance(v, dict):
                d = dict(v)
                if "name" not in d and "名称" not in d and "名字" not in d:
                    d["name"] = k
                out.append(d)
    return out


def _ent_name(e: dict) -> str:
    return _first(e, NAME_KEYS) or _first(e, ("id", "ID", "编号"))


def _ent_type(e: dict) -> str:
    t = e.get("type", None)
    if isinstance(t, list):
        t = next((x for x in t if isinstance(x, str) and x.strip()), "")
    t = _s(t) or _first(e, TYPE_KEYS) or _s(e.get("__group__"))
    return t


def _is_noise_type(t: str) -> bool:
    tl = (t or "").lower()
    return any(h in tl for h in NOISE_TYPE_HINTS)


def _convert_one(raw: dict) -> tuple[dict, dict]:
    """单块 raw → 规范 raw。返回 (canonical, meta)。"""
    meta = {"dropped_ent": 0, "dropped_rel": 0, "id_resolved": 0,
            "unresolved": 0, "tuple_rel": 0, "str_rel": 0}

    ents0 = _ent_dicts(raw)
    id2name: dict[str, str] = {}
    names: set[str] = set()
    ents: list[dict] = []
    seen: set[str] = set()
    for e in ents0:
        name = _ent_name(e).strip()
        t = _ent_type(e)
        if not name:
            continue
        # id → name 映射（供关系端点解引用）
        _id = _s(e.get("id") or e.get("ID") or e.get("编号") or e.get("ID编号") or "")
        if _id and _id != name:
            id2name[_id] = name
        if _is_noise_type(t) or RE_STRUCT_NAME.match(name):
            meta["dropped_ent"] += 1
            continue
        if is_generic_speaker(name):
            meta["dropped_ent"] += 1
            continue
        if name in seen:
            continue
        seen.add(name)
        names.add(name)
        aliases = e.get("aliases") or e.get("别名") or e.get("别称") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        aliases = [a.strip() for a in aliases if isinstance(a, str) and a.strip()]
        desc = _first(e, DESC_KEYS)
        ents.append({"name": name, "type": t or "", "aliases": aliases, "desc": desc[:80]})

    # 关系
    rels0 = raw.get("relations")
    if rels0 is None:
        rels0 = raw.get("relationships")
    if isinstance(rels0, dict):
        rels0 = list(rels0.values())
    if not isinstance(rels0, list):
        rels0 = []

    # 端点解析：名字本身 / id→name / 声称的 object_name
    def resolve(v: str) -> str:
        v = (v or "").strip()
        if not v:
            return ""
        if v in names:
            return v
        if v in id2name:
            meta["id_resolved"] += 1
            return id2name[v]
        # 形态 "E01 嚼嚼松果"：id + 空格 + 名字（hy4flash 常见写法）
        parts = v.split(None, 1)
        if len(parts) == 2:
            if parts[0] in id2name:
                meta["id_resolved"] += 1
                return id2name[parts[0]]
            if parts[1] in names:
                meta["id_resolved"] += 1
                return parts[1]
            # id 归一到数字（模型偶尔写 E1 / E001 混用）
            num = re.sub(r"^[A-Za-z]+", "", parts[0]).lstrip("0")
            for k, nm in id2name.items():
                if re.sub(r"^[A-Za-z]+", "", k).lstrip("0") == num and num:
                    meta["id_resolved"] += 1
                    return nm
        # 形态 "E01:嚼嚼松果" / "E01_嚼嚼松果"
        for sep in (":", "：", "_", "-", "|"):
            if sep in v:
                a, b = v.split(sep, 1)
                if a in id2name:
                    meta["id_resolved"] += 1
                    return id2name[a]
                if b in names:
                    meta["id_resolved"] += 1
                    return b
        return ""  # 解析不了 → 丢该端点

    rels: list[dict] = []
    for r in rels0:
        if isinstance(r, dict):
            src_raw = _first(r, SRC_KEYS)
            dst_raw = _first(r, DST_KEYS)
            pred = _first(r, PRED_KEYS)
            ev = _first(r, EVID_KEYS)
            # 个别模型把端点放在 object_id / subject_id，且附 object_name
            if not src_raw:
                src_raw = _first(r, ("subject_name", "subject_id", "subject"))
            if not dst_raw:
                dst_raw = _first(r, ("object_name", "object_id", "object"))
            conf = r.get("confidence")
        elif isinstance(r, (list, tuple)) and len(r) >= 3:
            src_raw, pred, dst_raw = str(r[0]), str(r[1]), str(r[2])
            ev = str(r[3]) if len(r) > 3 else ""
            conf = r[4] if len(r) > 4 and isinstance(r[4], (int, float)) else None
            meta["tuple_rel"] += 1
        elif isinstance(r, str) and r.strip():
            # "A 关系 B" 空格分三段
            parts = r.strip().split()
            if len(parts) >= 3:
                src_raw, pred, dst_raw = parts[0], "".join(parts[1:-1]), parts[-1]
                ev = r.strip()
                conf = None
                meta["str_rel"] += 1
            else:
                meta["dropped_rel"] += 1
                continue
        else:
            meta["dropped_rel"] += 1
            continue

        s = resolve(str(src_raw))
        d = resolve(str(dst_raw))
        if not s or not d or s == d or not pred:
            meta["dropped_rel"] += 1
            if src_raw or dst_raw:
                meta["unresolved"] += 1
            continue
        out = {"src": s, "relation": pred.strip()[:40], "dst": d,
               "evidence": (ev or "").strip()[:120]}
        if isinstance(conf, (int, float)):
            out["confidence"] = float(conf)
        rels.append(out)

    canon = {"entities": ents, "relations": rels}
    return canon, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    s = get_settings()
    chunks = P.load_chunks(s)
    cache = ExtractionCache(s.cache_dir)

    def which(c):
        for m in NEW_MODELS:
            k = cache_key(c, m, PROMPT_VERSION)
            if cache.get_raw(k) is not None:
                return m, k
        return None, None

    todo = [(c, *which(c)) for c in chunks]
    todo = [(c, m, k) for c, m, k in todo if m]
    print(f"新缓存块: {len(todo)}")

    agg = Counter()
    changed = 0
    out_report = []
    for c, m, k in todo:
        raw = cache.get_raw(k)
        canon, meta = _convert_one(raw)
        agg.update(meta)
        n_ent0 = len(raw.get("entities") or []) if isinstance(raw.get("entities"), list) else -1
        agg["raw_ent"] += len(canon["entities"])
        agg["raw_rel"] += len(canon["relations"])
        if canon["relations"] or canon["entities"]:
            changed += 1
        out_report.append({
            "chunk_id": c.chunk_id, "model": m, "key": k,
            "raw_ent": n_ent0, "canon_ent": len(canon["entities"]),
            "canon_rel": len(canon["relations"]), **meta})
        if args.apply:
            p = Path(cache._path(k))
            # 备份原文件
            bp = BACKUP / k[:2] / (k + ".json")
            bp.parent.mkdir(parents=True, exist_ok=True)
            if not bp.exists():
                shutil.copy2(p, bp)
            # 写回：raw 换成规范形态；原 raw 留档在 raw_before_struct
            d = json.loads(p.read_text(encoding="utf-8"))
            d["raw_before_struct"] = d.get("raw")
            d["raw"] = canon
            d["struct_v"] = "s1"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)

    print("conv stats:", dict(agg))
    print("blocks with usable content:", changed)
    REPORT.write_text(json.dumps({"agg": dict(agg), "blocks": out_report},
                                 ensure_ascii=False), encoding="utf-8")
    print("report →", REPORT)
    if not args.apply:
        print("(dry-run; add --apply to write)")
    return 0


if __name__ == "__main__":
    sys.exit(main())



