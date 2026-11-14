# -*- coding: utf-8 -*-
"""plot 图「来源派生字段」落盘器（P10 Fandom 来源隔离 · plot 侧）。

用途
----
把 `plot_corpus_<cid>.json` 里**语料层已有**的 `source_kind` 字段，派生到
`plot_graph_<cid>.json` 的**边上**，让「这条边背后是正片还是 UP 主考据」在图里可见。

改动范围（**仅此一处**）
------------------------
* 只写 `data/knowledge/plot_graph_wu_ming_zhe.json`；
* 只在边的 dict 末尾**追加**两个字段，不删除、不重写任何既有字段：
    - `evidence_source_kinds`: list[str]（已排序、去重）——该边 `evidence[]` 全部条目
      解析到的 `source_kind` 集合；取值域 ⊆ {canon, canon_zh, official, analysis}。
    - `has_analysis_evidence`: bool——是否含 `analysis`（UP 主考据解读）来源。
* 默认 `--label-scope analysis-only`：**只给含 analysis 证据的边加字段**，
  其余边保持逐字节不变；字段缺席即代表「纯正片/官方来源」。
* `--label-scope all` 可给全部边加字段（另一种口径，默认不用）。

为什么新增字段而不复用既有 `source`
----------------------------------
边上原有的 `source` 是**抽取方式**（`plot_transcript`=转写文稿抽取 / `manual`=人工），
目前分布 `{plot_transcript: 23344, manual: 1}`。它既不是来源分级、也**无法**表达
「正片 vs UP 主考据」——23344 条边里绝大多数都是转写抽取，其中既有正片也有考据。
若复用 `source`，要么破坏既有语义（下游按 `source == "conversation"` 之类统计会串值），
要么把「抽取方式」这一维度覆盖丢失。故按 `docs/plot-graph-rag/corpus/剧情清洗注意事项.md`
E1「新增字段不破坏旧读」原则，另开字段。

本脚本**不**解决什么
------------------
只做**标注**。检索期策略（S2：默认只取 canon、analysis 降权/过滤）**未**实施，
检索行为与执行本脚本前逐字节一致。

用法
----
  干跑(默认):  ./.venv/Scripts/python.exe scripts/plot_graph_source_kind.py
  落盘:        同上 --apply
  全边标注:    同上 --apply --label-scope all
  幂等:        可重复执行；第二次执行输出与第一次逐字节相同（无变更时不写盘）。
退出码: 0=成功(含干跑) / 1=校验失败(不写盘) / 2=文件缺失。
零网络调用；只读语料与图，写盘前自动备份 + 原子替换（tmp -> replace）。
"""
import argparse
import hashlib
import io
import json
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

DEFAULT_GRAPH = ROOT / "data/knowledge/plot_graph_wu_ming_zhe.json"
DEFAULT_CORPUS = ROOT / "data/knowledge/plot_corpus_wu_ming_zhe.json"

FIELD_KINDS = "evidence_source_kinds"
FIELD_HAS_ANALYSIS = "has_analysis_evidence"
ANALYSIS = "analysis"
ALLOWED_KINDS = {"canon", "canon_zh", "official", "analysis"}


def sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_corpus_index(corpus: dict):
    """hash -> {source_kind} 与 doc_id -> {source_kind}（都已验证 1:1 无冲突）。"""
    chunks = corpus["chunks"] if isinstance(corpus, dict) and "chunks" in corpus else corpus
    by_hash: dict[str, set] = {}
    by_doc: dict[str, set] = {}
    for c in chunks:
        sk = c.get("source_kind")
        if sk is not None:
            by_hash.setdefault(c["hash"], set()).add(sk)
            by_doc.setdefault(c["doc_id"], set()).add(sk)
    return by_hash, by_doc, chunks


def edge_source_kinds(edge: dict, by_hash: dict, by_doc: dict):
    """返回 (source_kind 集合, 未解析的 evidence 条目数)。hash 优先，doc_id 兜底。"""
    kinds: set = set()
    unresolved = 0
    for ev in edge.get("evidence") or []:
        if not isinstance(ev, dict):
            unresolved += 1
            continue
        h, d = ev.get("hash"), ev.get("doc_id")
        if h is not None and h in by_hash:
            kinds |= by_hash[h]
        elif d is not None and d in by_doc:
            kinds |= by_doc[d]
        else:
            unresolved += 1
    return kinds, unresolved


def main() -> int:
    ap = argparse.ArgumentParser(description="plot 图来源派生字段落盘器（P10 plot 侧）")
    ap.add_argument("--graph", default=str(DEFAULT_GRAPH))
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--apply", action="store_true", help="默认干跑；加此参数才写盘")
    ap.add_argument("--label-scope", choices=["analysis-only", "all"], default="analysis-only",
                    help="analysis-only(默认): 只标注含 analysis 的边；all: 标注全部边")
    ap.add_argument("--version-tag", default=time.strftime("%Y%m%d_%H%M%S"))
    args = ap.parse_args()

    gpath, cpath = Path(args.graph), Path(args.corpus)
    for p in (gpath, cpath):
        if not p.exists():
            print(f"[FAIL] 文件缺失: {p}")
            return 2

    print(f"图   : {gpath}  sha16={sha16(gpath)}")
    print(f"语料 : {cpath}  sha16={sha16(cpath)}")
    g = load_json(gpath)
    corpus = load_json(cpath)
    by_hash, by_doc, chunks = build_corpus_index(corpus)

    print(f"语料 chunks: {len(chunks)} | hash 索引: {len(by_hash)} | doc_id 索引: {len(by_doc)}")
    sk_dist = Counter(c.get("source_kind") for c in chunks)
    print("语料 source_kind 分布: " + " ".join(f"{k}={v}" for k, v in sorted(sk_dist.items())))

    edges = g["edges"]
    ents_before = len(g["entities"])
    print(f"实体: {ents_before} | 边: {len(edges)}")

    # ---- 派生 ----
    per_edge: list[set] = []
    set_dist = Counter()
    unresolved_total = 0
    resolve_by_hash = resolve_by_doc = 0
    for e in edges:
        kinds, unres = edge_source_kinds(e, by_hash, by_doc)
        unresolved_total += unres
        for ev in e.get("evidence") or []:
            if isinstance(ev, dict):
                if ev.get("hash") in by_hash:
                    resolve_by_hash += 1
                elif ev.get("doc_id") in by_doc:
                    resolve_by_doc += 1
        bad = kinds - ALLOWED_KINDS
        if bad:
            print(f"[FAIL] 出现取值域外的 source_kind: {sorted(bad)}")
            return 1
        per_edge.append(kinds)
        set_dist[tuple(sorted(kinds))] += 1

    n_analysis = sum(1 for s in per_edge if ANALYSIS in s)
    n_pure = sum(1 for s in per_edge if s == {ANALYSIS})
    n_mixed = n_analysis - n_pure
    print(f"evidence 条目: 按 hash 解析 {resolve_by_hash} | 仅按 doc_id 兜底 {resolve_by_doc}"
          f" | 未解析 {unresolved_total}")
    print("按「派生 source_kind 集合」分组（边数）:")
    for k, v in sorted(set_dist.items(), key=lambda kv: (-kv[1], kv[0])):
        tag = "  <- 含 analysis" if ANALYSIS in k else ""
        print(f"  {v:>6}  [{' '.join(k) or '(空)'}]{tag}")
    print(f"含 analysis 证据的边: {n_analysis}（纯 analysis {n_pure} + 混合 {n_mixed}）")
    print(f"未解析的边: {sum(1 for s in per_edge if not s)} | 未解析 evidence 条目: {unresolved_total}")

    # ---- 变更判定（只追加字段，其余逐字段不变）----
    target_idx = [i for i, s in enumerate(per_edge)
                  if args.label_scope == "all" or ANALYSIS in per_edge[i]]
    changes = 0
    for i in target_idx:
        e = edges[i]
        want = sorted(per_edge[i])
        if e.get(FIELD_KINDS) != want:
            changes += 1
        elif e.get(FIELD_HAS_ANALYSIS) is not (ANALYSIS in per_edge[i]):
            changes += 1
    already = len(target_idx) - changes
    print(f"标注范围={args.label_scope} | 目标边 {len(target_idx)} | 需变更 {changes} | 已是最新 {already}")

    plan = json.loads(json.dumps(g))  # deep copy，供干跑预演与后检
    for i in target_idx:
        plan["edges"][i][FIELD_KINDS] = sorted(per_edge[i])
        plan["edges"][i][FIELD_HAS_ANALYSIS] = ANALYSIS in per_edge[i]

    # ---- 后检：实体/边计数不变；既有字段逐边深比较必须完全相同 ----
    errs = []
    if len(plan["entities"]) != ents_before:
        errs.append(f"实体数变化 {ents_before} -> {len(plan['entities'])}")
    if len(plan["edges"]) != len(edges):
        errs.append(f"边数变化 {len(edges)} -> {len(plan['edges'])}")
    if json.dumps(plan.get("fingerprint"), sort_keys=True) != json.dumps(g.get("fingerprint"), sort_keys=True):
        errs.append("fingerprint 被改动")
    if plan.get("alias_index") != g.get("alias_index"):
        errs.append("alias_index 被改动")
    if plan.get("anchored") != g.get("anchored"):
        errs.append("anchored 被改动")
    if json.dumps(plan["entities"], sort_keys=True) != json.dumps(g["entities"], sort_keys=True):
        errs.append("entities 被改动")
    target_set = set(target_idx)
    for i, (a, b) in enumerate(zip(edges, plan["edges"])):
        a_base = {k: v for k, v in a.items() if k not in (FIELD_KINDS, FIELD_HAS_ANALYSIS)}
        b_base = {k: v for k, v in b.items() if k not in (FIELD_KINDS, FIELD_HAS_ANALYSIS)}
        if b_base != a_base:
            errs.append(f"边 #{i} 既有字段被改动")
            break
        want_keys = set(a_base) | {FIELD_KINDS, FIELD_HAS_ANALYSIS} if i in target_set else set(a)
        if set(b) != want_keys:
            errs.append(f"边 #{i} 字段集异常: {sorted(set(b))} 期望 {sorted(want_keys)}")
            break
    if errs:
        for m in errs[:10]:
            print(f"  [后检] {m}")
        print("[FAIL] 后检未全绿，不写盘。")
        return 1

    body = json.dumps(plan, ensure_ascii=False).encode("utf-8")
    new_sha = hashlib.sha256(body).hexdigest()[:16]
    print(f"落盘格式: 紧凑 JSON + LF（与 GraphStore.save 一致）| 预演 sha16 = {new_sha}")

    if changes == 0:
        print("[NOCHANGE] 已是最新状态，无需写盘。")
        return 0
    if not args.apply:
        print("[DRY-RUN] 校验全绿。加 --apply 才写盘。")
        return 0

    bdir = gpath.parent / "backups"
    bdir.mkdir(exist_ok=True)
    bpath = bdir / f"{gpath.name}.bak_{args.version_tag}"
    shutil.copy2(gpath, bpath)
    tmp = gpath.with_name(gpath.name + ".tmp")
    tmp.write_bytes(body)
    tmp.replace(gpath)
    after = sha16(gpath)
    print(f"[APPLIED] 备份 -> {bpath}")
    print(f"          新图 -> {gpath}")
    print(f"          sha16 {sha16(bpath)} -> {after}")
    if after != new_sha:
        print("[FAIL] 落盘后指纹与预演不符！")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
