"""编排器接入通道注册表的验收测试（波次 3 最高风险的一步）。

这个文件守的是**分桶语义**，不是"接口能跑通"：

    `_gather_context` 返回 ``(chunks, profile_chunks, plot_chunks, graph_chunks,
    cmprag_chunks)`` 五元组，下游 `_build_prompt` → `persona_prompt` 把这五桶
    **分开渲染、各自独立字符预算**（plot 2400 / graph 1200 / cmprag 2800）。
    一旦把注册表返回的扁平 chunks 列表直接塞进某个桶，剧情块与 lore 资料就会混排：
    提示词字节变化 → 角色说话方式变化 → 预算分配失效。而这类回归**不会报错**，
    只会让回复"怪怪的"，功能测试全绿也照样漏出去。

所以这里的核心断言是**逐桶逐条文本相等**（拿改造前的四路硬编码路径当基准），
而不是"返回了非空列表"。用真实适配器（`channels/*.py`）包 stub 检索实现，
这样测的是"适配器 + 注册表 + 编排器分桶"这条完整链路，而不是替身之间的自娱自乐。

覆盖 a–e 五组（tasks 里点名的验收项）：
  a) 默认 4 通道启用 → 五桶与改造前逐条一致（回归基准）
  b) 关掉 plot_graph → plot 桶为空，其余桶不受影响
  c) 只启用 lore_vector → 其余三桶为空
  d) 某通道抛异常 → 该桶为空、其余正常、不抛到调用方
  e) 全关 → 五桶全空，对话仍能完成

另加两组"语义容易错但测不出来"的：
  f) web 的双闸（面板勾选 ∪ 请求体 use_web），且默认不跑；
  g) 未映射到桶的新通道不猜归属（不混排进别人的桶）。
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.emotion.detector import KeywordEmotionDetector
from roleplay.core.knowledge.channels.compendium import CompendiumChannel
from roleplay.core.knowledge.channels.lore_graph import LoreGraphChannel
from roleplay.core.knowledge.channels.lore_vector import LoreVectorChannel
from roleplay.core.knowledge.channels.plot_graph import PlotGraphChannel
from roleplay.core.knowledge.registry import ChannelRegistry
from roleplay.core.llm.mock import MockLLMProvider
from roleplay.core.orchestrator import ChatOrchestrator
from roleplay.core.rag.memory import InMemoryVectorStore
from roleplay.core.types import RetrievalContext as RetrievalContextForTest
from roleplay.core.types import RetrievedChunk
from roleplay.models.chat import ChatRequest

# 默认启用集合（与 factory.DEFAULT_ENABLED_CHANNELS 同序，但这里写死是为了
# "通道集合变了这条测试仍应该能表达默认语义"，而不是跟着实现漂移）。
DEFAULT_ENABLED = ["lore_vector", "plot_graph", "lore_graph", "compendium"]


# ══════════════════════ 测试替身（底层检索实现） ══════════════════════


class _StubStore:
    """知识库替身：`asearch` 返回固定块（带固定分数与命名空间）。"""

    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = list(chunks)
        self.calls: list[dict] = []

    async def asearch(self, query, top_k=3, namespaces=None, hybrid=False,
                      hybrid_alpha=0.45, candidate_mult=30):
        self.calls.append({"query": query, "top_k": top_k,
                           "namespaces": list(namespaces or [])})
        return list(self._chunks)[:top_k]


class _StubPlotRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = list(chunks)

    def retrieve(self, query, top_chunks=6, lexical_fallback=2):
        return list(self._chunks)[: max(0, top_chunks + lexical_fallback)]


class _StubPlotRegistry:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.retriever = _StubPlotRetriever(chunks)
        self.calls = 0

    def get(self, character_id=None):
        self.calls += 1
        return self.retriever


class _StubGraphSearcher:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = list(chunks)

    def retrieve(self, query):
        return list(self._chunks)


class _StubGraphRegistry:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.searcher = _StubGraphSearcher(chunks)
        self.calls = 0

    def get(self, character_id=None):
        self.calls += 1
        return self.searcher


class _StubCompendiumSearcher:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = list(chunks)

    def retrieve(self, query, role_names=None):
        return list(self._chunks)


class _StubCompendiumRegistry:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.searcher = _StubCompendiumSearcher(chunks)
        self.calls = 0

    def get(self):
        self.calls += 1
        return self.searcher


class _BoomChannel:
    """在 `enabled()` 就炸的通道：验证注册表调度层护栏（不是适配器内的护栏）。"""

    name = "boom_dispatch"
    label = "boom"
    kind = "vector"

    def __init__(self) -> None:
        self.calls = 0

    def enabled(self) -> bool:
        raise RuntimeError("enabled() 炸了")

    def describe(self, *, enabled: bool):  # pragma: no cover - 测试不用
        raise RuntimeError("never")

    async def retrieve(self, ctx):  # pragma: no cover - 不该被调用
        self.calls += 1
        raise RuntimeError("never")


# ══════════════════════ 固定输入 ══════════════════════

# 分数量级刻意拉开（plot 0.9 / cmprag 0.8 / lore 0.7 / graph 0.45）：
# 若编排器误把四路混进一个桶，排序会立刻改变顺序，断言能抓到。
def _fixtures():
    """每条通道的固定产出（顺序即检索器本身的次序，不做任何重排）。"""
    lore = [
        RetrievedChunk(text="lore-甲：无名者害怕打雷。", score=0.71,
                       metadata={"namespace": "lore_wu_ming_zhe"}),
        RetrievedChunk(text="lore-乙：她住在旧城区。", score=0.66,
                       metadata={"namespace": "lore_wu_ming_zhe"}),
    ]
    plot = [
        RetrievedChunk(text="plot-甲：她在第三章烧掉了信。", score=0.93,
                       metadata={"namespace": "plot_wu", "via": "plot_graph"}),
        RetrievedChunk(text="plot-乙：她与康斯坦丁在雨里告别。", score=0.88,
                       metadata={"namespace": "plot_wu", "via": "plot_lexical"}),
    ]
    graph = [
        RetrievedChunk(text="graph-甲：康斯坦丁 —养母→ 无名者。", score=0.45,
                       metadata={"namespace": "graph_wu", "via": "graph"}),
    ]
    cmprag = [
        RetrievedChunk(text="cmprag-甲：「你不该来这儿。」（无名者）", score=0.81,
                       metadata={"namespace": "cmprag", "via": "cmprag"}),
        RetrievedChunk(text="cmprag-乙：「我记得那年的雪。」（无名者）", score=0.79,
                       metadata={"namespace": "cmprag", "via": "cmprag"}),
    ]
    return lore, plot, graph, cmprag


def _build_registry(lore, plot, graph, cmprag, *, enabled=None,
                    extra_channels=()):
    """按生产装配顺序（lore_vector / plot_graph / lore_graph / compendium）注册真实适配器。

    用真实适配器而不是自造 stub 通道：本测试要证明的是"波次 2 的适配器
    接到编排器后仍保持既有桶语义"，替换成 stub 就把被测对象换掉了。
    """
    reg = ChannelRegistry(default_enabled=list(enabled or DEFAULT_ENABLED))
    reg.register(LoreVectorChannel(_StubStore(lore)))
    reg.register(PlotGraphChannel(_StubPlotRegistry(plot)))
    reg.register(LoreGraphChannel(_StubGraphRegistry(graph)))
    reg.register(CompendiumChannel(_StubCompendiumRegistry(cmprag)))
    for ch in extra_channels:
        reg.register(ch)
    return reg


def _legacy_orch(lore, plot, graph, cmprag) -> ChatOrchestrator:
    """改造前的形态：无注册表，四路硬编码检索全部接同一批 stub 实现。"""
    return ChatOrchestrator(
        llm=MockLLMProvider(),
        emotion=KeywordEmotionDetector(enabled=False),
        rag=InMemoryVectorStore(),
        enable_emotion=False,
        enable_longterm=False,
        enable_profile=False,
        session_memory=None,
        knowledge_base=_StubStore(lore),
        plot_graph=_StubPlotRegistry(plot),
        plot_graph_enabled=True,
        graph_registry=_StubGraphRegistry(graph),
        graph_enabled=True,
        compendium=_StubCompendiumRegistry(cmprag),
        compendium_enabled=True,
    )


def _registry_orch(reg, lore, plot, graph, cmprag) -> ChatOrchestrator:
    """改造后：同一个构造函数 + 注入注册表（生产路径走的就是这条）。

    刻意**不**传 plot_graph / graph_registry / compendium / knowledge_base：
    注册表路径下这些旧参数不该再决定检索行为，否则"面板切了没生效"会被
    "旧参数还在偷偷检索"掩盖。只保留 rag（多数脚本都会给，且无注册表时是兜底）。
    """
    return ChatOrchestrator(
        llm=MockLLMProvider(),
        emotion=KeywordEmotionDetector(enabled=False),
        rag=InMemoryVectorStore(),
        enable_emotion=False,
        enable_longterm=False,
        enable_profile=False,
        session_memory=None,
        channels=reg,
    )


def _gather(orch: ChatOrchestrator, *, message="打雷了怎么办", use_web=False):
    req = ChatRequest(session_id="s", message=message, use_web=use_web,
                      character_id="x")
    return asyncio.run(orch._gather_context(req, None, "x"))


def _texts(bucket: list) -> list[str]:
    return [c.text for c in bucket]


def _run(coro):
    return asyncio.run(coro)


# ══════════════════════ a) 回归基准：默认 4 通道 ══════════════════════


def test_default_channels_reproduce_legacy_buckets_exactly():
    """默认 4 通道启用时，五桶与改造前**逐条文本相同**（最强的回归断言）。

    这是本任务唯一的"没有变坏"的证明：不是"能跑"，而是"输出一个字都没动"。
    """
    lore, plot, graph, cmprag = _fixtures()
    legacy = _gather(_legacy_orch(lore, plot, graph, cmprag))
    reg = _build_registry(lore, plot, graph, cmprag)
    new = _gather(_registry_orch(reg, lore, plot, graph, cmprag))

    assert len(legacy) == len(new) == 5
    labels = ["lore", "profile", "plot", "graph", "cmprag"]
    for label, old_bucket, new_bucket in zip(labels, legacy, new):
        assert _texts(new_bucket) == _texts(old_bucket), (
            f"{label} 桶内容与改造前不一致：改造前={_texts(old_bucket)} "
            f"改造后={_texts(new_bucket)}"
        )
    # 顺带确认基准本身不是"两边都空"的假通过
    assert _texts(new[0]) == ["lore-甲：无名者害怕打雷。", "lore-乙：她住在旧城区。"]
    assert _texts(new[2]) == ["plot-甲：她在第三章烧掉了信。", "plot-乙：她与康斯坦丁在雨里告别。"]
    assert _texts(new[3]) == ["graph-甲：康斯坦丁 —养母→ 无名者。"]
    assert _texts(new[4]) == ["cmprag-甲：「你不该来这儿。」（无名者）",
                              "cmprag-乙：「我记得那年的雪。」（无名者）"]


def test_default_channels_keep_scores_and_metadata_per_bucket():
    """桶内块的分数与 metadata 也要原样保留（渲染用的来源标签靠它）。"""
    lore, plot, graph, cmprag = _fixtures()
    reg = _build_registry(lore, plot, graph, cmprag)
    buckets = _gather(_registry_orch(reg, lore, plot, graph, cmprag))
    assert [c.score for c in buckets[2]] == [0.93, 0.88]
    assert [c.metadata.get("via") for c in buckets[2]] == ["plot_graph", "plot_lexical"]
    assert buckets[3][0].metadata.get("via") == "graph"
    assert buckets[4][0].metadata.get("via") == "cmprag"


def test_lore_bucket_reordering_does_not_change_rendered_prompt():
    """注册表会按分数**全局**重排块，lore 桶的原始次序因此可能与改造前不同
    （长期记忆块分数高时会被提到 lore 资料前面）。这里验证**渲染结果仍然逐字节相同**：

        `persona_prompt._filter_chunks` 在分组相对门之后会对合并结果
        `sort(key=score, reverse=True)`，所以提示词里的资料次序只由分数决定，
        与传入次序无关。也就是说"桶内原始次序变了"不构成回归，真正要守的是
        提示词字节。

    把这个已验证的事实写成测试，是为了防止后人"为了对齐原始次序"去改动
    注册表或编排器——那才是真正的越界（注册表重排是波次 2 的既定语义）。
    """
    from roleplay.core.knowledge.channels.lore_vector import LoreVectorChannel
    from roleplay.core.knowledge.registry import ChannelRegistry
    from roleplay.core.persona_prompt import build_rag_context

    class _Store:
        async def asearch(self, query, top_k=3, namespaces=None, hybrid=False,
                          hybrid_alpha=0.45, candidate_mult=30):
            return [
                RetrievedChunk(text="lore-A", score=0.60,
                               metadata={"namespace": "lore_x"}),
                RetrievedChunk(text="lore-B", score=0.40,
                               metadata={"namespace": "lore_x"}),
            ]

    class _Mem:
        async def retrieve(self, query, top_k=3, character_id=None):
            return [
                RetrievedChunk(text="mem-C", score=0.90,
                               metadata={"namespace": "events:x", "ts": 1.0}),
                RetrievedChunk(text="mem-D", score=0.60,
                               metadata={"namespace": "events:x", "ts": 1.0}),
            ]

    card = type("C", (), {"knowledge_scope": ["lore_x", "events"], "entity_aliases": {}})()
    reg = ChannelRegistry(default_enabled=["lore_vector"])
    reg.register(LoreVectorChannel(_Store(), memory_tier=_Mem()))
    res = _run(reg.retrieve(
        RetrievalContextForTest(query="q", character_id="x",
                                enabled_channels=("lore_vector",), max_chunks=3,
                                character_card=card)
    ))
    legacy = [
        RetrievedChunk(text="lore-A", score=0.60, metadata={"namespace": "lore_x"}),
        RetrievedChunk(text="lore-B", score=0.40, metadata={"namespace": "lore_x"}),
        RetrievedChunk(text="mem-C", score=0.90,
                       metadata={"namespace": "events:x", "ts": 1.0}),
        RetrievedChunk(text="mem-D", score=0.60,
                       metadata={"namespace": "events:x", "ts": 1.0}),
    ]
    assert [c.text for c in legacy] != [c.text for c in res.chunks], (
        "本用例的前提是注册表确实重排了（否则这条测试没在守任何东西）"
    )
    assert build_rag_context(list(res.chunks)) == build_rag_context(legacy), (
        "重排后渲染出的资料块必须与改造前逐字节一致"
    )


# ══════════════════════ b) 关掉 plot_graph ══════════════════════


def test_disabling_plot_graph_empties_only_plot_bucket():
    """关掉剧情通道后，plot 桶必须**真的空**，其余三桶一字不变。

    "真的空"是重点：跳过检索但仍渲染旧内容（缓存/闭包残留）是这类改造最常见
    的假生效，表现为用户关了通道却还能看到剧情块。
    """
    lore, plot, graph, cmprag = _fixtures()
    reg = _build_registry(lore, plot, graph, cmprag)
    baseline = _gather(_registry_orch(reg, lore, plot, graph, cmprag))

    reg.set_enabled(["lore_vector", "lore_graph", "compendium"])
    after = _gather(_registry_orch(reg, lore, plot, graph, cmprag))

    assert after[2] == [], "plot 桶必须为空，而不是仍渲染旧剧情块"
    assert _texts(after[0]) == _texts(baseline[0])
    assert _texts(after[3]) == _texts(baseline[3])
    assert _texts(after[4]) == _texts(baseline[4])


def test_disabled_channel_is_not_dispatched_at_all():
    """关掉的通道连 `get()` 都不该被调用（省掉 PPR/加载开销，也避免副作用）。"""
    lore, plot, graph, cmprag = _fixtures()
    plot_registry = _StubPlotRegistry(plot)
    reg = ChannelRegistry(default_enabled=["lore_vector"])
    reg.register(LoreVectorChannel(_StubStore(lore)))
    reg.register(PlotGraphChannel(plot_registry))

    buckets = _gather(_registry_orch(reg, lore, plot, graph, cmprag))
    assert buckets[2] == []
    assert plot_registry.calls == 0, "未启用的通道不应被调度（否则白花 CPU）"


# ══════════════════════ c) 只启用 lore_vector ══════════════════════


def test_only_lore_vector_leaves_other_buckets_empty():
    lore, plot, graph, cmprag = _fixtures()
    reg = _build_registry(lore, plot, graph, cmprag, enabled=["lore_vector"])
    buckets = _gather(_registry_orch(reg, lore, plot, graph, cmprag))
    assert _texts(buckets[0]) == ["lore-甲：无名者害怕打雷。", "lore-乙：她住在旧城区。"]
    assert buckets[2] == []
    assert buckets[3] == []
    assert buckets[4] == []
    assert buckets[1] == []  # 画像通道独立，但没有 profile 实例


# ══════════════════════ d) 单通道异常 ══════════════════════


def test_channel_exception_empties_only_its_bucket():
    """图 RAG 适配器内部抛异常 → cmprag 桶空，其余三桶照常，异常不上抛。

    适配器基类已经把业务异常收敛成降级结果；此处验证"收敛后的空结果"确实只影响
    自己的桶，而不是被编排器当成整轮失败。
    """
    lore, plot, graph, _cmprag = _fixtures()

    class _BoomCompendium:
        def get(self):
            raise RuntimeError("图谱文件损坏")

    reg = ChannelRegistry(default_enabled=DEFAULT_ENABLED)
    reg.register(LoreVectorChannel(_StubStore(lore)))
    reg.register(PlotGraphChannel(_StubPlotRegistry(plot)))
    reg.register(LoreGraphChannel(_StubGraphRegistry(graph)))
    reg.register(CompendiumChannel(_BoomCompendium()))

    buckets = _gather(_registry_orch(reg, lore, plot, graph, []))
    assert buckets[4] == [], "抛异常的通道 → 自己的桶为空"
    assert _texts(buckets[0]) == ["lore-甲：无名者害怕打雷。", "lore-乙：她住在旧城区。"]
    assert len(buckets[2]) == 2
    assert len(buckets[3]) == 1


def test_dispatch_layer_exception_does_not_escape():
    """通道在 `enabled()` 就炸（注册表调度层异常）→ 该桶空，其余正常，不上抛。"""
    lore, _, _, _ = _fixtures()
    reg = ChannelRegistry(default_enabled=["lore_vector", "boom_dispatch"])
    reg.register(LoreVectorChannel(_StubStore(lore)))
    boom = _BoomChannel()
    reg.register(boom)

    buckets = _gather(_registry_orch(reg, lore, [], [], []))
    assert _texts(buckets[0]) == ["lore-甲：无名者害怕打雷。", "lore-乙：她住在旧城区。"]
    assert buckets[2] == [] and buckets[3] == [] and buckets[4] == []


def test_registry_itself_blowing_up_does_not_escape():
    """注册表整体炸掉（外部对象不可信）→ 全空但**不抛**，对话继续。"""
    lore, plot, graph, cmprag = _fixtures()

    class _ExplodingRegistry(ChannelRegistry):
        async def retrieve(self, ctx):  # noqa: D401
            raise RuntimeError("registry 崩了")

    reg = _ExplodingRegistry(default_enabled=DEFAULT_ENABLED)
    reg.register(LoreVectorChannel(_StubStore(lore)))
    orch = _registry_orch(reg, lore, plot, graph, cmprag)
    buckets = _gather(orch)
    assert [len(b) for b in buckets] == [0, 0, 0, 0, 0]


# ══════════════════════ e) 全关 ══════════════════════


def test_all_channels_disabled_yields_empty_buckets_but_chat_completes():
    """全关是显式支持的语义：五桶全空，但一轮对话照常完成（不崩、不报错）。"""
    lore, plot, graph, cmprag = _fixtures()
    reg = _build_registry(lore, plot, graph, cmprag)
    reg.set_enabled([])
    orch = _registry_orch(reg, lore, plot, graph, cmprag)

    buckets = _gather(orch)
    assert [len(b) for b in buckets] == [0, 0, 0, 0, 0]

    res = _run(orch.run(ChatRequest(session_id="s", message="随便聊聊")))
    assert res.response.reply, "全关时对话仍必须有回复"
    assert "打雷" not in res.response.reply  # 没注入 lore 上下文（mock 会回显用户输入）


def test_all_disabled_prompt_has_no_context_blocks():
    """全关时提示词里不该出现任何资料块头（"关了还渲染"是假生效的另一种形态）。"""
    lore, plot, graph, cmprag = _fixtures()
    reg = _build_registry(lore, plot, graph, cmprag)
    reg.set_enabled([])
    orch = _registry_orch(reg, lore, plot, graph, cmprag)
    prompt, _, _ = _run(orch._prepare(ChatRequest(session_id="s", message="打雷了")))
    for marker in ("【角色资料库", "【剧情记忆", "【关系脉络", "【亲历场景"):
        assert marker not in prompt, f"全关时提示词仍含 {marker}"


# ══════════════════════ f) web 的双闸 ══════════════════════


def test_web_not_dispatched_by_default():
    """web 默认不参与（每轮发真实网络请求 + 写知识库，必须显式开）。"""
    lore, plot, graph, cmprag = _fixtures()
    seen: list[str] = []

    class _WebStub:
        name = "web"
        label = "web"
        kind = "web"

        def enabled(self):
            return True

        def describe(self, *, enabled):  # pragma: no cover
            raise RuntimeError("never")

        async def retrieve(self, ctx):
            seen.append("web")
            from roleplay.core.types import RetrievalResult
            return RetrievalResult()

    reg = _build_registry(lore, plot, graph, cmprag, extra_channels=[_WebStub()])
    orch = _registry_orch(reg, lore, plot, graph, cmprag)

    _gather(orch, use_web=False)
    assert seen == [], "面板未勾 + 请求体未开 → 联网通道不该跑"

    _gather(orch, use_web=True)
    assert seen == ["web"], "请求体 use_web=True → 本轮必须联网（原有单轮语义不能丢）"

    reg.set_enabled(list(DEFAULT_ENABLED) + ["web"])
    _gather(orch, use_web=False)
    assert seen == ["web", "web"], "面板勾了 → 每轮都跑（否则面板显示已开启却从不检索）"


def test_unmapped_channel_does_not_pollute_other_buckets():
    """注册表里出现未映射到桶的新通道 → 忽略并告警，绝不猜归属混排。"""
    lore, plot, graph, cmprag = _fixtures()
    seen: list[str] = []

    class _NewChannel:
        name = "future_channel"
        label = "未来通道"
        kind = "vector"

        def enabled(self):
            return True

        def describe(self, *, enabled):  # pragma: no cover
            raise RuntimeError("never")

        async def retrieve(self, ctx):
            seen.append("future")
            from roleplay.core.types import RetrievalResult
            return RetrievalResult(chunks=[
                RetrievedChunk(text="未来块：不该混进任何桶", score=0.99,
                               metadata={"namespace": "future"})
            ])

    reg = _build_registry(lore, plot, graph, cmprag,
                          enabled=list(DEFAULT_ENABLED) + ["future_channel"],
                          extra_channels=[_NewChannel()])
    buckets = _gather(_registry_orch(reg, lore, plot, graph, cmprag))
    assert seen == ["future"], "新通道应被调度（不静默吞掉它的调用）"
    for bucket in buckets:
        assert "未来块：不该混进任何桶" not in _texts(bucket)


# ══════════════════════ 遗留路径不受影响 ══════════════════════


def test_legacy_path_without_registry_still_retrieves():
    """未注入注册表（41 个脚本的构造方式）→ 仍走四路硬编码检索，不静默少上下文。"""
    lore, plot, graph, cmprag = _fixtures()
    buckets = _gather(_legacy_orch(lore, plot, graph, cmprag))
    assert _texts(buckets[0]) == ["lore-甲：无名者害怕打雷。", "lore-乙：她住在旧城区。"]
    assert len(buckets[2]) == 2 and len(buckets[3]) == 1 and len(buckets[4]) == 2


# ══════════════════════ 最强断言：提示词逐字节一致 ══════════════════════


def _full_prompt(orch: ChatOrchestrator) -> str:
    """跑一遍 `_prepare` 并拼出**完整**提示词（含分层模式的 system_blocks + user_prefix）。

    只比 `system_prompt` 会漏掉大部分上下文块：P1-1 分层模式下 context_blocks 都在
    `layers` 里，system_prompt 只留核心人设。不拼上的话，"两块内容不同"会假通过。
    """
    req = ChatRequest(session_id="s", message="打雷了怎么办", character_id="x")
    system_prompt, _emotion, _cid, layers = _run(orch._prepare_full(req))
    if layers is None:
        return system_prompt
    return "\n<<BLOCK>>\n".join(list(layers.system_blocks) + [layers.user_prefix or ""])


def test_full_prompt_is_byte_identical_between_legacy_and_registry_paths():
    """默认 4 通道下，两条路径产出的**完整提示词逐字节相同**。

    这是本任务最终要守的东西：不是"桶里有块"，而是"模型看到的字符串没变"。
    提示词字节一变，角色说话方式就会变，而功能测试（回复非空、状态码 200）
    完全看不出来——只有这条断言能拦住。
    """
    lore, plot, graph, cmprag = _fixtures()
    legacy_prompt = _full_prompt(_legacy_orch(lore, plot, graph, cmprag))
    reg = _build_registry(lore, plot, graph, cmprag)
    new_prompt = _full_prompt(_registry_orch(reg, lore, plot, graph, cmprag))

    # 先确认基准非空（否则"两边都空"会假通过）
    assert "lore-甲" in legacy_prompt
    assert "plot-甲" in legacy_prompt
    assert legacy_prompt == new_prompt, "改造后提示词与改造前不一致（分桶语义被破坏）"
