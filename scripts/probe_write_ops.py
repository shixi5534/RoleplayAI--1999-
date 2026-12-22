"""写操作实测：LLM 切换 / 角色 CRUD / 网页入库 / 复读与质量守卫。

设计原则（与 probe_all_features.py 一致，但针对**会改数据**的端点）：

1. **每步都留痕**：打印请求体与真实响应（状态码 + 关键字段），不靠"看起来对"。
2. **必须可回滚**：LLM 切换会写 .env，角色 CRUD 会写 data/characters，
   所以脚本开头记录原值、结尾无条件还原，并在还原后**读回验证**。
3. **不碰主数据**：知识库上传用独立 namespace（probe_qa），结束即删，
   不动 lore_wu_ming_zhe / docs / web。

用法：
    $env:PYTHONPATH="src"
    .venv\\Scripts\\python.exe -X utf8 scripts/probe_write_ops.py
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx

BASE = "http://127.0.0.1:8000"
TIMEOUT = 180.0

results: list[dict[str, Any]] = []


def record(area: str, name: str, ok: bool, detail: str, degraded: bool = False) -> None:
    status = "PASS" if ok and not degraded else ("DEGRADED" if ok else "FAIL")
    results.append({"area": area, "name": name, "status": status, "detail": detail})
    print(f"  [{status:<8}] {name:<40} {detail[:130]}")


def jget(c: httpx.Client, path: str, **kw) -> tuple[int, Any]:
    r = c.get(BASE + path, timeout=TIMEOUT, **kw)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, r.text[:300]


def jpost(c: httpx.Client, path: str, **kw) -> tuple[int, Any]:
    r = c.post(BASE + path, timeout=TIMEOUT, **kw)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, r.text[:300]


def jput(c: httpx.Client, path: str, **kw) -> tuple[int, Any]:
    r = c.put(BASE + path, timeout=TIMEOUT, **kw)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, r.text[:300]


def jdelete(c: httpx.Client, path: str, **kw) -> tuple[int, Any]:
    r = c.delete(BASE + path, timeout=TIMEOUT, **kw)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, r.text[:300]


def main() -> int:  # noqa: C901
    c = httpx.Client()
    print("=" * 78)
    print("写操作实测（每步留痕，结尾无条件回滚）")
    print("=" * 78)

    # ── 记录原始状态 ──
    st, llm_before = jget(c, "/api/llm/config")
    if st != 200:
        print(f"无法读取 LLM 配置：{st} {llm_before}")
        return 1
    orig_provider = llm_before["provider"]
    orig_model = llm_before["model"]
    orig_base = llm_before["base_url"]
    print(
        f"\n原始 LLM：provider={orig_provider} model={orig_model} base={orig_base}"
    )

    env_path = Path(".env")
    env_before = env_path.read_text(encoding="utf-8")

    # 从 .env 取真实 api_key：/api/llm/test 与 /api/llm/switch 的语义都是
    # 「api_key 为空 = 本次不覆盖」，对 openai provider 会真的用空 key 发请求，
    # 必然 401。若不带上真实 key，失败反映的是调用方式不对，不是功能坏了。
    env_api_key = ""
    for line in env_before.splitlines():
        if line.startswith("ROLEPLAY_LLM_API_KEY="):
            env_api_key = line.split("=", 1)[1].strip()
            break

    try:
        # ═══════════ 1) LLM 切换（写 .env + 热重载） ═══════════
        print("\n── 1. LLM 配置热切换 ──")
        st, cfg = jget(c, "/api/llm/config")
        record(
            "模型配置",
            "GET /api/llm/config",
            st == 200 and "model" in (cfg or {}),
            f"{st} model={cfg.get('model') if isinstance(cfg, dict) else cfg}",
        )

        # 切到 ollama（本地，必然可达性可验证），再切回原值
        st, sw = jpost(
            c,
            "/api/llm/switch",
            json={
                "provider": "openai",
                "model": orig_model,
                "base_url": orig_base,
                "api_key": "",
            },
        )
        ok_sw = st == 200 and isinstance(sw, dict) and sw.get("ok") is True
        record(
            "模型配置",
            "POST /api/llm/switch（切回同值）",
            ok_sw,
            f"{st} ok={sw.get('ok') if isinstance(sw, dict) else sw} "
            f"detail={str(sw.get('detail') if isinstance(sw, dict) else '')[:70]}",
        )

        # 切换是否真的落盘：读 .env 验证
        env_after_sw = env_path.read_text(encoding="utf-8")
        persisted = f"ROLEPLAY_LLM_MODEL={orig_model}" in env_after_sw
        record(
            "模型配置",
            "切换结果落盘 .env",
            persisted,
            "ROLEPLAY_LLM_MODEL 已写入" if persisted else "未在 .env 找到写入",
        )

        # 切换后模型仍可用（热重载真的生效）
        st, t = jpost(
            c,
            "/api/llm/test",
            json={
                "provider": "openai",
                "model": orig_model,
                "base_url": orig_base,
                "api_key": env_api_key,
            },
        )
        ok_t = st == 200 and isinstance(t, dict) and t.get("ok") is True
        record(
            "模型配置",
            "热重载后 /api/llm/test 仍可用",
            ok_t,
            f"{st} ok={t.get('ok') if isinstance(t, dict) else t}",
        )

        # ═══════════ 2) 角色 CRUD ═══════════
        print("\n── 2. 角色 创建/读取/更新/激活/删除 ──")
        st, lst = jget(c, "/api/characters")
        n_before = len(lst.get("characters", [])) if isinstance(lst, dict) else -1
        record(
            "角色系统",
            f"GET 列表（现有 {n_before} 个）",
            st == 200 and n_before >= 1,
            f"{st} count={n_before}",
        )

        probe_cid = f"__probe_qa_{int(time.time())}"
        st, cr = jpost(
            c,
            "/api/characters",
            json={
                "name": "探针角色",
                "description": "自动化写操作实测临时角色，测完即删",
                "personality": "严谨、简洁",
                "first_mes": "你好。",
            },
        )
        created = st in (200, 201)
        # create 不接受 cid 参数：cid 由 store.create 生成，必须从响应取
        probe_cid = (cr or {}).get("id") if isinstance(cr, dict) else probe_cid
        record(
            "角色系统",
            "POST 创建角色",
            created and bool(probe_cid),
            f"{st} id={probe_cid} {str(cr)[:70]}",
        )

        st, got = jget(c, f"/api/characters/{probe_cid}")
        # 注意：GET /{cid} 返回 {id, card}，人设字段在 card 里，不在顶层
        card_obj = (got or {}).get("card", {}) if isinstance(got, dict) else {}
        record(
            "角色系统",
            "GET 读回新建角色",
            st == 200 and card_obj.get("name") == "探针角色",
            f"{st} card.name={card_obj.get('name')!r}",
        )

        st, up = jput(
            c,
            f"/api/characters/{probe_cid}",
            json={"description": "已更新的描述"},
        )
        ok_up = st == 200
        st2, got2 = jget(c, f"/api/characters/{probe_cid}")
        card2 = (got2 or {}).get("card", {}) if isinstance(got2, dict) else {}
        updated = card2.get("description") == "已更新的描述"
        record(
            "角色系统",
            "PUT 更新并读回验证",
            ok_up and updated,
            f"put={st} card.description={card2.get('description')!r}",
        )

        st, act = jget(c, "/api/characters/active")
        orig_active = (act or {}).get("id") if isinstance(act, dict) else None
        record(
            "角色系统",
            "GET 当前激活角色",
            st == 200,
            f"{st} id={orig_active}",
        )

        st, a = jpost(c, f"/api/characters/{probe_cid}/activate")
        st_a, act_after = jget(c, "/api/characters/active")
        activated = (
            st == 200
            and isinstance(act_after, dict)
            and act_after.get("id") == probe_cid
        )
        record(
            "角色系统",
            "POST 激活并读回验证",
            activated,
            f"activate={st} active_now={(act_after or {}).get('id') if isinstance(act_after, dict) else act_after}",
        )

        # 还原激活
        if orig_active:
            jpost(c, f"/api/characters/{orig_active}/activate")

        st, de = jdelete(c, f"/api/characters/{probe_cid}")
        st_g, _ = jget(c, f"/api/characters/{probe_cid}")
        deleted = st == 200 and st_g == 404
        record(
            "角色系统",
            "DELETE 删除并确认 404",
            deleted,
            f"delete={st} 再读={st_g}",
        )

        # ═══════════ 3) 知识库写入（独立 namespace，结束即删） ═══════════
        print("\n── 3. 知识库 上传/检索/删除（独立 namespace） ──")
        probe_ns = "__probe_qa_ns"
        marker = "量子纠缠观测实验编号QA20261209"
        doc_text = (
            f"# 探针文档\n\n这是自动化实测写入的临时文档。\n\n"
            f"{marker}，用于验证上传→检索→删除全链路。\n"
        )
        st, up = jpost(
            c,
            "/api/knowledge/upload",
            files={"file": ("probe_qa.md", doc_text.encode(), "text/markdown")},
            data={"ns": probe_ns},
        )
        ok_upload = st == 200 and isinstance(up, dict) and up.get("doc_id")
        doc_id = (up or {}).get("doc_id") if isinstance(up, dict) else None
        record(
            "知识库写",
            "POST /upload（独立 ns）",
            ok_upload,
            f"{st} doc_id={doc_id} stored={(up or {}).get('stored') if isinstance(up, dict) else up}",
        )

        if doc_id:
            # 检索：跨 namespace 搜唯一标记，验证真的入库可召回
            time.sleep(1.0)
            st, s = jget(
                c,
                "/api/knowledge/search",
                params={"q": marker, "top_k": 5, "ns": probe_ns},
            )
            hits = (s or {}).get("results") or (s or {}).get("hits") or []
            record(
                "知识库写",
                "上传内容可被检索召回",
                st == 200 and len(hits) > 0,
                f"{st} hits={len(hits)}",
            )

            st, dn = jdelete(
                c, f"/api/knowledge/documents/{doc_id}", params={"ns": probe_ns}
            )
            record(
                "知识库写",
                "DELETE 删除文档",
                st == 200,
                f"{st} {str(dn)[:80]}",
            )

        # ═══════════ 4) 复读守卫 ═══════════
        print("\n── 4. 复读守卫（注入历史后看提示词是否带禁用短语） ──")
        cid = orig_active or "wu_ming_zhe"
        sid = f"__probe_rep_{int(time.time())}"
        repeated = "窗外的蛾子又往亮处扑了，很蠢，也很像人。"
        # 造两轮同样的历史
        st, r1 = jpost(
            c,
            "/chat",
            json={"message": "你在看什么？", "session_id": sid, "character_id": cid},
        )
        record(
            "复读守卫",
            "首轮对话可用（为守卫准备历史）",
            st == 200,
            f"{st} len={len(str((r1 or {}).get('reply','')))}",
        )

        # 直接查 /chat 是否有 debug 字段暴露提示词；没有就退回源码级验证
        st, h = jget(c, f"/api/sessions/{sid}/history")
        hist = (h or {}).get("history", []) if isinstance(h, dict) else []
        record(
            "复读守卫",
            "会话历史可读（守卫输入源）",
            st == 200 and len(hist) > 0,
            f"{st} turns={len(hist)}",
        )

        # 复读守卫的核心是「把最近 assistant 原话变成禁用短语」——纯函数可直测
        from roleplay.core.repetition_guard import (
            build_repetition_block,
            extract_recent_phrases,
            find_violations,
        )

        phrases = extract_recent_phrases(
            [{"role": "assistant", "content": repeated},
             {"role": "assistant", "content": repeated}],
            window=8,
            max_phrases=8,
        )
        block = build_repetition_block(phrases)
        vio = find_violations(f"好的。{repeated}", phrases)
        record(
            "复读守卫",
            "历史原话 → 禁用短语 → 命中违规",
            len(phrases) > 0 and len(vio) > 0 and bool(block),
            f"phrases={len(phrases)} violations={len(vio)} block_len={len(block or '')}",
        )
        # 用户原话不得成为禁用短语
        user_only = extract_recent_phrases(
            [{"role": "user", "content": repeated}], window=8, max_phrases=8
        )
        record(
            "复读守卫",
            "用户原话不进入禁用短语",
            user_only == [],
            f"phrases={user_only}",
        )

        # 质量守卫：身份出戏 / 客服腔 / 替对方做动作
        from roleplay.core.quality_guard import find_quality_violations

        q_cases = [
            ("作为AI，我无法回答这个问题。", "identity"),
            ("好的，希望这对你有帮助", "service"),
            ("*你转过身，眼泪掉下来*", "format"),
        ]
        hit = []
        for text, kind in q_cases:
            vs = find_quality_violations(text)
            kinds = [v.kind for v in vs]
            hit.append(kind in kinds)
        record(
            "质量守卫",
            "三类出戏全部命中（identity/service/format）",
            all(hit),
            f"命中={hit}",
        )
        # 正常回复不得误伤
        clean = find_quality_violations("窗外的雨一直没停，她把杯子推到一边。")
        record(
            "质量守卫",
            "正常回复零误伤",
            clean == [],
            f"violations={len(clean)}",
        )
        jpost(c, "/chat/clear", json={"session_id": sid})

    finally:
        # ═══════════ 无条件回滚 ═══════════
        print("\n── 回滚 ──")
        env_path.write_text(env_before, encoding="utf-8")
        print("  .env 已还原")

        # 删掉可能残留的探针角色
        for cid_guess in [p for p in [probe_cid] if p]:
            try:
                c.delete(BASE + f"/api/characters/{cid_guess}", timeout=30)
            except Exception:  # noqa: BLE001
                pass

        st, cfg2 = jget(c, "/api/llm/config")
        restored = (
            st == 200
            and cfg2.get("model") == orig_model
            and cfg2.get("provider") == orig_provider
        )
        print(
            f"  还原后读回：provider={cfg2.get('provider')} model={cfg2.get('model')} "
            f"{'✓ 一致' if restored else '✗ 不一致'}"
        )

    # ── 汇总 ──
    print("\n" + "=" * 78)
    n_pass = sum(1 for r in results if r["status"] == "PASS")
    n_deg = sum(1 for r in results if r["status"] == "DEGRADED")
    n_fail = sum(1 for r in results if r["status"] == "FAIL")
    print(f"合计 {len(results)} 项：PASS {n_pass} / DEGRADED {n_deg} / FAIL {n_fail}")
    if n_fail:
        print("\n失败项：")
        for r in results:
            if r["status"] == "FAIL":
                print(f"  - {r['name']}: {r['detail']}")
    print("=" * 78)
    return 0 if n_fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
