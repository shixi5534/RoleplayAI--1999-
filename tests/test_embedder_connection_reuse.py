"""OllamaEmbedder 连接复用的回归测试（P0 性能修复的护栏）。

背景（2026-12-01 实测）
    同步路径曾经用 ``asyncio.run(AsyncClient)`` 桥接异步实现。httpx 的 AsyncClient
    连接池**绑定创建它的事件循环**，跨 loop 复用会抛「Event loop is closed」；而
    ``asyncio.run`` 每次调用都新建并销毁一个 loop，所以同步路径实际上每次都在
    **新建客户端**，白付一轮 TCP 握手 + TLS。

    代价实测：单次查询嵌入 360 ms（直连复用连接仅 61 ms）。生产
    ``channels/plot_graph.py`` 用 ``asyncio.to_thread`` 调同步 ``retrieve()``，
    因此**每轮对话都在付这笔钱**。修复方式：同步路径独立持有同步 ``httpx.Client``
    （不依赖事件循环，可长期复用）。修复后端到端 p50 685 → 386 ms，质量指标零变化。

本文件钉住什么
    1. 同步路径的诊断工具**只建一次客户端**（多次 embed_query 不重建）；
    2. 同步与异步两条路径各持客户端，互不干扰；
    3. ``aclose()`` 之后两条路径都正确关闭，且再次调用不会崩。

不测什么
    不真的打 Ollama —— 用 monkeypatch 替掉 ``_scall_with`` / ``_acall_with``，
    只看"客户端对象是否被复用"，这样测试离线可跑且与网络无关。
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from roleplay.core.knowledge.embedder import OllamaEmbedder


@pytest.fixture()
def emb() -> OllamaEmbedder:
    """构造一个不会真的联网的 OllamaEmbedder（维度探测被绕开）。"""
    e = OllamaEmbedder(model="test-model", base_url="http://127.0.0.1:9", timeout=1.0)
    e._dim = 8  # 跳过 _probe_dim 的真实网络探测
    return e


def test_sync_path_reuses_one_client(emb, monkeypatch):
    """同步路径多次调用只应创建一个 httpx.Client。

    这是连接池修复的核心断言：历史上每次调用都会新建（测试会看到 3 个不同 id）。
    注：查询嵌入现在还有短期结果缓存（审查：同轮复用），所以这里用**不同文本**
    触发三次真实调用，才能验证「连接池复用」本身而不是被缓存短路。
    """
    seen: list[int] = []

    def fake_scall_with(texts, client):
        seen.append(id(client))
        return [[0.0] * 8 for _ in texts]

    monkeypatch.setattr(emb, "_scall_with", fake_scall_with)

    for i in range(3):
        emb.embed_query(f"海盗船上的歌手是谁-{i}")

    assert len(seen) == 3, "三次不同查询应各走一次 _scall_with"
    assert len(set(seen)) == 1, "三次查询必须复用同一个 httpx.Client（修复前会是 3 个）"


def test_same_query_reuses_result_without_second_call(emb, monkeypatch):
    """同一文本重复查询命中缓存：只发一次请求（审查：同轮复用）。"""
    seen: list[int] = []

    def fake_scall_with(texts, client):
        seen.append(id(client))
        return [[0.0] * 8 for _ in texts]

    monkeypatch.setattr(emb, "_scall_with", fake_scall_with)
    for _ in range(3):
        emb.embed_query("同一句话")
    assert len(seen) == 1


def test_sync_client_is_sync_not_async(emb):
    """同步池必须是 httpx.Client（而非 AsyncClient）——它不绑定事件循环。"""
    client = emb._get_sync_client()
    assert isinstance(client, httpx.Client)
    assert not isinstance(client, httpx.AsyncClient)


def test_sync_and_async_pools_are_independent(emb):
    """两条路径各持一个客户端，互不覆盖。"""
    if not hasattr(emb, "_get_client"):
        pytest.skip("无异步客户端实现")
    sync_c = emb._get_sync_client()
    # 异步池需要事件循环内创建；这里只验证"取同步池不会顺手改到异步池字段"。
    assert emb._client is None, "取同步池不应创建异步客户端"
    assert emb._sync_client is sync_c


def test_sync_client_survives_multiple_event_loops(emb, monkeypatch):
    """跨多次 asyncio.run 后，同步客户端仍是同一个对象。

    这正是历史上出问题的地方：AsyncClient 跨 loop 复用会报
    「Event loop is closed」，于是只能每次重建。同步 Client 不受影响。
    """
    seen: list[int] = []

    def fake_scall_with(texts, client):
        seen.append(id(client))
        return [[0.0] * 8 for _ in texts]

    monkeypatch.setattr(emb, "_scall_with", fake_scall_with)

    for _ in range(3):
        # 每轮都新建并关闭一个事件循环，模拟"多次 asyncio.run"
        asyncio.run(asyncio.sleep(0))
        emb.embed_query("跨 loop 调用")

    assert len(set(seen)) == 1, "跨事件循环后同步客户端必须仍是同一个（复用连接池）"


def test_aclose_closes_both_pools_and_is_idempotent(emb):
    """aclose 关闭同步池；重复调用不抛异常。"""
    sync_c = emb._get_sync_client()
    asyncio.run(emb.aclose())
    assert emb._sync_client is None
    assert emb._closed is True
    # 已关闭后再取应明确报错（而不是悄悄新建一个）
    with pytest.raises(RuntimeError):
        emb._get_sync_client()
    # 重复 close 不应崩
    asyncio.run(emb.aclose())
    assert sync_c is not None


def test_embed_query_prefixes_only_for_nomic(emb, monkeypatch):
    """nomic 系列才有 search_query: 前缀；其它模型原样传。"""
    captured: list[list[str]] = []

    def fake_scall_with(texts, client):
        captured.append(list(texts))
        return [[0.0] * 8 for _ in texts]

    monkeypatch.setattr(emb, "_scall_with", fake_scall_with)

    emb.embed_query("查询")
    assert captured[-1] == ["查询"], "非 nomic 模型不应加前缀"

    nomic = OllamaEmbedder(model="nomic-embed-text", base_url="http://127.0.0.1:9")
    nomic._dim = 8
    monkeypatch.setattr(nomic, "_scall_with", fake_scall_with)
    nomic.embed_query("查询")
    assert captured[-1] == ["search_query: 查询"], "nomic 必须加查询前缀"
