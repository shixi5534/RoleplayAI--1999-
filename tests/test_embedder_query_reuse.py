"""审查「回复延迟实测补充项 1」：同一句话每轮只嵌入一次。

背景（实测）：一轮对话里同一句用户输入会被嵌入 3 次（知识库 2 路检索 + 用户画像 1 路）。
三个请求并发发给 Ollama，单次只要 0.1–0.4 秒的调用被拖到 0.6–3.9 秒，偶发 10 秒尖峰；
而首字要等这两个并行阶段（情感识别 / 本地检索）结束，于是首字延迟被放大。

本文件锁定修复后的契约：
- 同一文本的**并发**查询嵌入只发一次 HTTP（单飞）；
- 同一文本的**串行重复**查询命中短期缓存，不再发请求；
- 不同文本仍各自发请求（不能误合并）；
- 文档侧 aembed 不受影响（仍是逐批真实调用）。
"""
import asyncio

import pytest

from roleplay.core.knowledge.embedder import OllamaEmbedder


class _CountingEmbedder(OllamaEmbedder):
    """把 HTTP 层替换成计数器，只验证「发了几次请求」，不依赖真实 Ollama。"""

    def __init__(self):
        super().__init__(model="test-model", base_url="http://127.0.0.1:9")
        self.calls: list[list[str]] = []
        self._delay = 0.02

    async def _acall(self, texts):  # type: ignore[override]
        self.calls.append(list(texts))
        await asyncio.sleep(self._delay)
        return [[float(len(t))] for t in texts]


async def test_concurrent_same_query_embeds_once():
    """三路检索并发嵌入同一句话 → 只发 1 次 HTTP（这是每轮省 0.5–3.5 秒的关键）。"""
    emb = _CountingEmbedder()
    user_input = "我今天有点累，想聊聊工作上的事"
    results = await asyncio.gather(
        emb.aembed_query(user_input),
        emb.aembed_query(user_input),
        emb.aembed_query(user_input),
    )
    assert len(emb.calls) == 1, f"应只发 1 次请求，实际 {len(emb.calls)}"
    # 三路拿到同一个向量（语义一致）
    assert results[0] == results[1] == results[2]


async def test_sequential_same_query_hits_cache():
    """串行重复查询也命中缓存（如先检索知识库、再取画像）。"""
    emb = _CountingEmbedder()
    await emb.aembed_query("同一句话")
    await emb.aembed_query("同一句话")
    assert len(emb.calls) == 1


async def test_different_queries_are_not_merged():
    """不同文本必须各自请求——缓存不能误合并不同语义。"""
    emb = _CountingEmbedder()
    await asyncio.gather(
        emb.aembed_query("第一句话"), emb.aembed_query("第二句话")
    )
    assert len(emb.calls) == 2


async def test_document_side_embed_unaffected():
    """文档侧 aembed 不做单飞/缓存（索引构建必须真实逐条算）。"""
    emb = _CountingEmbedder()
    await emb.aembed(["文档一"])
    await emb.aembed(["文档一"])
    assert len(emb.calls) == 2


async def test_inflight_failure_propagates_and_does_not_poison():
    """在途请求失败时：等待方也失败（原有语义），且后续可以重试成功。"""

    class _Flaky(_CountingEmbedder):
        def __init__(self):
            super().__init__()
            self.fail_first = True

        async def _acall(self, texts):  # type: ignore[override]
            self.calls.append(list(texts))
            if self.fail_first:
                self.fail_first = False
                raise RuntimeError("模拟 Ollama 抖动")
            await asyncio.sleep(0)
            return [[1.0] for _ in texts]

    emb = _Flaky()
    with pytest.raises(Exception):
        await emb.aembed_query("会失败的一句")
    # 缓存里不应留下失败结果，重试应真实发请求并成功
    vec = await emb.aembed_query("会失败的一句")
    assert vec == [1.0]
    assert len(emb.calls) == 2


async def test_cache_ttl_expiry_forces_refetch(monkeypatch):
    """TTL 过期后重新请求（避免长时间返回陈旧向量）。"""
    emb = _CountingEmbedder()
    await emb.aembed_query("会过期")
    assert len(emb.calls) == 1
    # 把 TTL 当作已过期
    monkeypatch.setattr(OllamaEmbedder, "_QUERY_TTL", -1.0)
    await emb.aembed_query("会过期")
    assert len(emb.calls) == 2
