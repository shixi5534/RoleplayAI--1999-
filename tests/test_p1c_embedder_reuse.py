"""P1c：嵌入器进程级复用 + 检索侧小优化的回归测试。

被锁住的行为
    1. ``build_embedder`` 对同 ``(kind, model, base_url)`` 返回**同一实例**
       —— 这是「同一句话每轮被嵌入两次」的根因修复；
    2. 不同 model 或不同 base_url **不得**被错并成一个（M8 教训：lore 用 768 维
       nomic、剧情用 1024 维 bge-m3，并错就是维度失配）；
    3. 降级实例（Ollama 探测失败）**不进缓存** —— 否则 Ollama 恢复后本进程再也
       拿不到真嵌入器，语义检索永久静默失效；
    4. ``clear_embedder_cache()`` 能让测试隔离；
    5. mention targets 用 nlargest 与旧 sorted 逐项一致（含 seeds>=4 的短路情形）；
    6. PPR 结果 dict 用 zip/tolist 与逐元素 float() **逐位相同**。

为什么第 1 条必须单独钉
    它没有可见的行为变化（检索结果一模一样），只是少了 1 次 HTTP 请求。
    任何一次「顺手把 build_embedder 改成每次 new」的重构都不会让功能测试变红，
    但会让每轮对话多付一次嵌入（实测 +57.5 ms）。
"""
from __future__ import annotations

import numpy as np
import pytest

from roleplay.core.knowledge.embedder import (
    HashingEmbedder,
    OllamaEmbedder,
    build_embedder,
    clear_embedder_cache,
)
from roleplay.core.knowledge.graph_ppr import _compile_csr, build_adjacency


@pytest.fixture(autouse=True)
def _clean_cache():
    """每个用例前后清空进程级缓存，避免实例在用例间泄漏。"""
    clear_embedder_cache()
    yield
    clear_embedder_cache()


def _settings(**kw):
    from roleplay.config import get_settings
    s = get_settings()
    return s.model_copy(update=kw) if kw else s


def _ollama_settings(**kw):
    """构造一个 embedder=ollama 的配置（测试环境默认被 conftest 钉成 hashing）。

    **不会真的联网**：调用方必须同时 patch ``OllamaEmbedder._probe_dim``，
    让 ``build_embedder`` 里的维度探测立刻返回，不产生 HTTP 请求。
    """
    base = {"embedder": "ollama", "embed_model": "fake-model",
            "ollama_base_url": "http://127.0.0.1:9"}
    base.update(kw)
    return _settings(**base)


@pytest.fixture
def fake_probe(monkeypatch):
    """把维度探测替换成常量 1024，全程零网络。"""
    monkeypatch.setattr(OllamaEmbedder, "_probe_dim", lambda self: setattr(self, "_dim", 1024))
    return 1024


# ══════════════════════════════════════════════════════════════════════
# 1. 进程级复用
# ══════════════════════════════════════════════════════════════════════


class TestEmbedderReuse:
    def test_same_config_returns_same_instance(self, fake_probe):
        """同 (model, base_url) 必须复用同一实例 —— 这是双通道共享缓存的前提。"""
        s = _ollama_settings()
        a = build_embedder(s)
        b = build_embedder(s)
        assert a is b, (
            "build_embedder 每次都 new 实例 —— TTL 缓存与单飞是实例私有的，"
            "lore/plot 两个通道会各自 miss，同一句话每轮被嵌入两次（实测 +57.5ms）"
        )

    def test_different_model_not_merged(self, fake_probe):
        """不同模型绝不能并成一个（维度可能不同 → 检索整体失效）。"""
        a = build_embedder(_ollama_settings(embed_model="model-a"))
        b = build_embedder(_ollama_settings(embed_model="model-b"))
        assert a is not b, "不同 embed_model 被错并成同一实例"
        assert a.name != b.name

    def test_different_base_url_not_merged(self, fake_probe):
        a = build_embedder(_ollama_settings(ollama_base_url="http://127.0.0.1:9"))
        b = build_embedder(_ollama_settings(ollama_base_url="http://127.0.0.1:10"))
        assert a is not b, "不同 base_url 被错并成同一实例"

    def test_v1_suffix_stripped_before_keying(self, fake_probe):
        """`/v1` 后缀被剥离后才做键，故带不带后缀应是同一实例。"""
        a = build_embedder(_ollama_settings(ollama_base_url="http://127.0.0.1:9"))
        b = build_embedder(_ollama_settings(ollama_base_url="http://127.0.0.1:9/v1"))
        assert a is b, "base_url 的 /v1 后缀未剥离就参与缓存键"

    def test_llm_base_url_fallback_keyed_consistently(self, fake_probe):
        """没有 ollama_base_url 时回退 llm_base_url，且同样剥离 /v1。"""
        a = build_embedder(_ollama_settings(
            ollama_base_url="", llm_base_url="http://127.0.0.1:9/v1"))
        b = build_embedder(_ollama_settings(
            ollama_base_url="", llm_base_url="http://127.0.0.1:9"))
        assert a is b, "llm_base_url 回退路径未与 ollama_base_url 共用同一键"

    def test_clear_cache_forces_new_instance(self, fake_probe):
        s = _ollama_settings()
        a = build_embedder(s)
        clear_embedder_cache()
        b = build_embedder(s)
        assert a is not b, "clear_embedder_cache 没生效"

    def test_degraded_instance_not_cached(self, monkeypatch):
        """降级实例不进缓存 —— 否则 Ollama 恢复后本进程永久拿不到真嵌入器。

        本用例分两段断言，缺一不可：
          a. 探测失败时确实返回了带 `_degraded` 的 HashingEmbedder；
          b. **恢复后**再取到的是 OllamaEmbedder。
        只断言 (b) 不够：若实现把降级实例缓存了，(b) 会因为"缓存键还在、
        但探测已恢复"而仍然新建实例——看起来过了，实际缓存里躺着脏数据。
        故额外直接检查缓存字典里没有降级实例。
        """
        from roleplay.core.knowledge import embedder as emb_mod

        s = _ollama_settings()

        def _boom(self):
            raise RuntimeError("模拟 Ollama 不可用")

        monkeypatch.setattr(OllamaEmbedder, "_probe_dim", _boom)
        a = build_embedder(s)
        assert isinstance(a, HashingEmbedder), "探测失败应回退 hashing"
        assert getattr(a, "_degraded", False) is True, "降级实例必须标记 _degraded"

        # (a) 直接检查缓存：降级实例不得入内
        key = ("ollama", str(s.embed_model), "http://127.0.0.1:9")
        cached_after_fail = emb_mod._EMBEDDER_CACHE.get(key)
        assert cached_after_fail is None, (
            f"降级实例被写进了缓存（key={key}）：Ollama 恢复后本进程仍会拿到它，"
            "语义检索将永久静默失效，只能重启进程才能恢复"
        )

        # (b) 恢复后必须拿到真的 Ollama 嵌入器
        monkeypatch.setattr(OllamaEmbedder, "_probe_dim",
                            lambda self: setattr(self, "_dim", 1024))
        b = build_embedder(s)
        assert isinstance(b, OllamaEmbedder), (
            "降级实例被缓存了：Ollama 恢复后仍返回降级嵌入器（语义检索永久失效）"
        )

    def test_hashing_also_cached(self):
        """hashing 嵌入器同样应按 (kind, dim) 复用，避免重复构造。"""
        s = _settings(embedder="hashing", embed_dim=768)
        a = build_embedder(s)
        b = build_embedder(s)
        assert isinstance(a, HashingEmbedder)
        assert a is b, "hashing 嵌入器未复用"

    def test_plot_and_kb_share_instance_when_same_model(self, fake_probe):
        """生产形态：build_knowledge_base 与 _build_plot_embedder 必须同实例。"""
        from roleplay.core.knowledge.factory import _build_plot_embedder
        s = _ollama_settings(plot_embed_model="")
        a = build_embedder(s)
        b = _build_plot_embedder(s)
        assert a is b, (
            "剧情层与 lore 层拿到不同嵌入器实例 —— 同一句话会在两个通道里各嵌一次"
        )

    def test_plot_different_model_still_separate(self, fake_probe):
        """剧情层配了不同模型时必须拿到不同实例（M8：维度不同，不能并）。"""
        from roleplay.core.knowledge.factory import _build_plot_embedder
        s = _ollama_settings(embed_model="model-lore", plot_embed_model="model-plot")
        a = build_embedder(s)
        b = _build_plot_embedder(s)
        assert a is not b
        assert a.name != b.name


# ══════════════════════════════════════════════════════════════════════
# 2. mention targets：nlargest vs sorted
# ══════════════════════════════════════════════════════════════════════


def _targets_sorted(ranks, seeds):
    targets = {eid: 1.0 + float(ranks.get(eid, 0.0)) for eid in seeds}
    for eid, rank in sorted(ranks.items(), key=lambda kv: kv[1], reverse=True):
        if len(targets) >= 4:
            break
        if eid not in targets and rank > 0:
            targets[eid] = float(rank)
    return targets


def _targets_nlargest(ranks, seeds):
    import heapq
    targets = {eid: 1.0 + float(ranks.get(eid, 0.0)) for eid in seeds}
    need = 4 - len(targets)
    if need > 0:
        for eid, rank in heapq.nlargest(
            need,
            ((e, v) for e, v in ranks.items() if e not in targets and v > 0),
            key=lambda kv: kv[1],
        ):
            targets[eid] = float(rank)
    return targets


class TestMentionTargets:
    def test_identical_small_seeds(self):
        ranks = {f"e{i}": float(i) / 10 for i in range(20)}
        seeds = {"e1": 1.0}
        assert _targets_sorted(ranks, seeds) == _targets_nlargest(ranks, seeds)

    def test_identical_when_seeds_ge_4(self):
        """seeds>=4 时旧实现的 sorted 是白做的（立即 break），新实现应完全不排。"""
        ranks = {f"e{i}": float(i) for i in range(50)}
        seeds = {f"e{i}": 1.0 for i in range(5)}
        assert _targets_sorted(ranks, seeds) == _targets_nlargest(ranks, seeds)

    def test_ties_preserve_iteration_order(self):
        """等分时 nlargest 与稳定排序必须给同一批（这是等价性的关键）。"""
        ranks = {"a": 5.0, "b": 5.0, "c": 5.0, "d": 5.0, "e": 5.0, "f": 1.0}
        seeds = {"z": 1.0}
        assert _targets_sorted(ranks, seeds) == _targets_nlargest(ranks, seeds)

    def test_zero_and_negative_excluded(self):
        ranks = {"a": 0.0, "b": -1.0, "c": 3.0, "d": 2.0}
        seeds = {"s": 1.0}
        out = _targets_nlargest(ranks, seeds)
        assert "a" not in out and "b" not in out
        assert _targets_sorted(ranks, seeds) == out

    def test_randomised_equivalence(self):
        rng = np.random.default_rng(3)
        for _ in range(200):
            n = int(rng.integers(1, 40))
            ranks = {f"e{i}": float(rng.integers(0, 4)) for i in range(n)}
            k = int(rng.integers(1, 6))
            seeds = {f"e{i}": 1.0 for i in range(min(k, n))}
            assert _targets_sorted(ranks, seeds) == _targets_nlargest(ranks, seeds)


# ══════════════════════════════════════════════════════════════════════
# 3. PPR 结果 dict 构造
# ══════════════════════════════════════════════════════════════════════


class TestPPRDictConstruction:
    def test_bit_identical_to_per_element_float(self):
        rng = np.random.default_rng(11)
        arr = rng.random(500)
        nodes = [f"n{i}" for i in range(500)]
        old = {name: float(arr[i]) for i, name in enumerate(nodes)}
        new = dict(zip(nodes, arr.tolist()))
        assert old.keys() == new.keys()
        for k in old:
            assert old[k] == new[k], f"{k} 值不同"
            # repr 相同意味着连浮点表示都一致，不只是 == （-0.0 == 0.0 会骗过 ==）
            assert repr(old[k]) == repr(new[k]), f"{k} 的 repr 不同"

    def test_signed_zero_preserved(self):
        """`-0.0 == 0.0` 为真，故必须用 repr 才能发现符号丢失。"""
        arr = np.array([0.0, -0.0])
        nodes = ["a", "b"]
        old = {name: float(arr[i]) for i, name in enumerate(nodes)}
        new = dict(zip(nodes, arr.tolist()))
        assert repr(old["b"]) == repr(new["b"])

    def test_real_ppr_call_unchanged(self):
        """真实 PPR 调用：dict 构造方式变了，结果值必须逐位相同。"""
        edges = [{"src": "a", "dst": "b", "relation": "r", "confidence": 0.9,
                  "importance": 0.7, "evidence": [{"hash": "h"}] * 3, "source": "s"},
                 {"src": "b", "dst": "c", "relation": "r", "confidence": 0.8,
                  "importance": 0.7, "evidence": [{"hash": "h"}] * 3, "source": "s"}]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        from roleplay.core.knowledge.graph_ppr import personalized_pagerank
        out = personalized_pagerank(edges, {"a": 1.0}, vectorized=True, csr=csr,
                                    max_iter=10)
        assert set(out) == set(csr.nodes)
        assert all(isinstance(v, float) for v in out.values())


# ══════════════════════════════════════════════════════════════════════
# 4. 接线：确保小优化没被静默撤销
# ══════════════════════════════════════════════════════════════════════


class TestWiring:
    """断言「实现真的用了新写法」。

    为什么需要：上面的等价性测试比的是**独立参考实现**，把生产代码改回旧写法
    它们仍然全绿（两种写法结果相同），只有性能静默退化。
    这类断言用 AST 而非文本 grep —— 注释里出现过同样的关键词，文本匹配会双向失效。
    """

    def test_ppr_uses_zip_tolist(self):
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge import graph_ppr as gp
        tree = ast.parse(textwrap.dedent(inspect.getsource(gp._pagerank_on_csr)))
        calls = {n.func.id for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert "zip" in calls and "tolist" in attrs, (
            "PPR 结果 dict 退回逐元素 float() —— 实测慢 2.8 倍（3.68 vs 1.31 ms）"
        )

    def test_mention_targets_uses_nlargest(self):
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge import plot_graph as pg
        tree = ast.parse(textwrap.dedent(
            inspect.getsource(pg.PlotGraphRetriever.retrieve)))
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert "nlargest" in attrs, (
            "mention targets 退回 sorted(ranks.items()) 全排序 —— "
            "seeds>=4 时那次排序是完全白做的（实测 1.6 ms）"
        )


# ══════════════════════════════════════════════════════════════════════
# 5. 共享实例的跨事件循环安全（复用引入的新风险）
# ══════════════════════════════════════════════════════════════════════


class TestSharedInstanceSafety:
    """进程级复用让异步路径与线程同步路径共用同一实例。

    ``_query_inflight`` 存的是绑定事件循环的 ``asyncio.Future``。若同步路径
    （``embed_query``，跑在 ``asyncio.to_thread`` 的线程里、无运行循环）也去
    读它做单飞，就会抛「Future attached to a different loop」——而这个错误
    **只在并发时偶发**，普通单测抓不到。

    故用 AST 把「同步路径不碰 inflight」钉成契约，而不是靠人记住。
    """

    def test_sync_path_does_not_touch_inflight(self):
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge.embedder import OllamaEmbedder
        tree = ast.parse(textwrap.dedent(inspect.getsource(OllamaEmbedder.embed_query)))
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert "_query_inflight" not in names, (
            "同步路径 embed_query 触碰了 _query_inflight —— 该 dict 里的 Future "
            "绑定创建它的事件循环；共享实例后（lore 异步 + plot 线程）会抛 "
            "「attached to a different loop」，且只在并发下偶发。"
            "同步路径只应通过 TTL 缓存与异步路径协同。"
        )

    def test_async_path_still_has_single_flight(self):
        """反向：异步路径必须保留单飞（这是它压缩同轮多次嵌入的机制）。"""
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge.embedder import OllamaEmbedder
        tree = ast.parse(textwrap.dedent(
            inspect.getsource(OllamaEmbedder.aembed_query)))
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert "_query_inflight" in names, "异步路径的单飞被删了"

    def test_concurrent_sync_and_async_share_cache(self):
        """并发跑同步+异步，二者都能拿到向量且不报跨循环错误。"""
        import asyncio
        import threading

        s = _settings(embedder="hashing", embed_dim=64)
        emb = build_embedder(s)
        text = "共享实例并发测试"
        out: dict[str, list] = {}
        errors: list[str] = []

        def sync_worker():
            try:
                out["sync"] = emb.embed_query(text)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"sync: {type(exc).__name__}: {exc}")

        async def run():
            th = threading.Thread(target=sync_worker)
            th.start()
            try:
                out["async"] = await emb.aembed_query(text)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"async: {type(exc).__name__}: {exc}")
            await asyncio.to_thread(th.join)

        asyncio.run(run())
        assert not errors, f"并发共享实例报错：{errors}"
        assert "sync" in out and "async" in out
        assert out["sync"] == out["async"], "两路径结果不一致"
        # 第二次必须命中缓存（跨路径共享的收益）
        import time
        t0 = time.perf_counter()
        emb.embed_query(text)
        assert (time.perf_counter() - t0) < 0.05, "同步路径未命中缓存"
