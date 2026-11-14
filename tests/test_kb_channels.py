"""知识通道注册表 + 热切换 API 的验收测试（对应波次 2 知识库域任务）。

覆盖五组验收点（a-e），全部离线、不需要真索引：
  a) registry 能列出全部通道及其 available 状态
  b) 启用子集只调对应通道（stub 通道记录调用，不需要真检索）
  c) 单通道抛异常时其余通道仍返回结果，trace 记录降级
  d) PUT 后 GET 能读回，且重启后（重建 registry）仍生效
  e) 空启用集合的行为明确（全关，不回落默认）

为什么这些测试必须存在（本轮最容易被忽略的风险）：
    `api/knowledge.py` 此前 **12 条路由零测试**（涉及面总图 §4.3 点名的两个高危文件之一）。
    本次新增的 /channels 是"用户点了就立刻改检索行为"的接口——它出错的表现不是崩溃，
    而是"勾了没生效"或"关掉了还在跑"，两种都极难在人工验收里发现。
    所以这里用 stub 通道直接断言"哪些通道真的被调用过"，而不是只看 HTTP 200。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from roleplay.core.knowledge.channels.base import ChannelAdapter, ChannelOutcome
from roleplay.core.knowledge.ports import ChannelDescriptor, CHANNEL_KINDS, KIND_LABELS
from roleplay.core.knowledge.registry import ChannelRegistry
from roleplay.core.types import (
    RetrievalContext,
    RetrievalResult,
    RetrievedChunk,
    RetrieverPort,
)


# ══════════════════════ 测试替身 ══════════════════════


class StubChannel(ChannelAdapter):
    """可控的假通道：记录被调用次数，按需返回块 / 抛异常 / 装睡。"""

    def __init__(self, name: str, *, chunks: int = 1, score: float = 0.5,
                 boom: Exception | None = None, available: bool = True,
                 delay: float = 0.0, note: str = "") -> None:
        super().__init__()
        self.name = name
        self.label = f"stub-{name}"
        self.kind = "vector"
        self.calls = 0
        self._chunks = chunks
        self._score = score
        self._boom = boom
        self._available = available
        self._delay = delay
        self._note = note

    def enabled(self) -> bool:
        return self._available

    def note(self) -> str:
        return self._note

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        self.calls += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._boom is not None:
            raise self._boom
        return ChannelOutcome(
            chunks=[
                RetrievedChunk(text=f"{self.name}#{i}", score=self._score, metadata={})
                for i in range(self._chunks)
            ],
            candidates=self._chunks,
        )


def _run(coro):
    """跑协程（本文件不引入 pytest-asyncio：项目既有测试全是同步风格）。"""
    return asyncio.run(coro)


# ══════════════════════ a) 列出全部通道及 available ══════════════════════


def test_list_channels_reports_all_and_availability():
    """全部注册通道都要出现在列表里，且 available 正确反映"这台机器能不能跑"。"""
    reg = ChannelRegistry(default_enabled=["ok_one", "off_one"])
    reg.register(StubChannel("ok_one", available=True))
    reg.register(StubChannel("off_one", available=False, note="索引没建"))

    descs = reg.list_channels()
    assert [d.name for d in descs] == ["ok_one", "off_one"]

    ok, off = descs
    assert ok.available is True and ok.note == ""
    # enabled 与 available 必须是**两个独立字段**：off_one 被默认勾选（种子），
    # 但本机跑不起来 → enabled=True, available=False + note 给出原因。
    # 合成一个布尔值就会出现"灰掉的开关"，用户无从判断该改 .env 还是跑构建脚本。
    assert off.enabled is True and off.available is False
    assert off.note == "索引没建"


def test_descriptor_serializes_with_frontend_contract_keys():
    """序列化键名与前端读取的键逐字一致（改名即破前端，属于硬约束）。"""
    d = ChannelDescriptor(
        name="plot_graph", label="剧情记忆图谱", kind="graph",
        enabled=True, available=False, note="未构建",
    )
    payload = d.to_dict()
    # 前端 kb-api.js / kb-panel.js 读的就是这几个键
    for key in ("name", "label", "kind", "enabled", "available", "note"):
        assert key in payload, f"前端依赖的字段 {key} 缺失"
    assert payload["name"] == "plot_graph"
    # kind 受固定集合约束（前端按它分组渲染），自由字符串会让分组随实现漂移
    assert payload["kind"] in CHANNEL_KINDS
    assert payload["kind_label"] == KIND_LABELS["graph"]


def test_registry_describe_shape_matches_frontend_get_contract():
    """GET /channels 的载荷形状：{channels:[...], active:[...]}。"""
    reg = ChannelRegistry(default_enabled=["a"])
    reg.register(StubChannel("a"))
    reg.register(StubChannel("b"))

    data = reg.describe()
    assert isinstance(data["channels"], list) and len(data["channels"]) == 2
    assert data["active"] == ["a"]
    assert {c["name"] for c in data["channels"]} == {"a", "b"}


# ══════════════════════ b) 启用子集只调对应通道 ══════════════════════


def test_enabled_subset_only_invokes_those_channels():
    """勾选的才跑：未被勾选的通道**一次都不能被调用**（不是跑了再丢弃）。"""
    reg = ChannelRegistry(default_enabled=["x"])
    x, y, z = StubChannel("x"), StubChannel("y"), StubChannel("z")
    for ch in (x, y, z):
        reg.register(ch)

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert x.calls == 1
    assert y.calls == 0 and z.calls == 0
    assert len(res.chunks) == 1

    # 换成只勾 y：现在轮到 x 不被调用
    reg.set_enabled(["y"])
    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert y.calls == 1
    assert x.calls == 1  # 只有第一次那一轮，本轮没再调用
    assert len(res.chunks) == 1


def test_request_level_enabled_channels_overrides_persisted_set():
    """请求级 enabled_channels 必须能压过持久化集合（单轮"本轮联网"靠它）。"""
    reg = ChannelRegistry(default_enabled=["x"])
    x, y = StubChannel("x"), StubChannel("y")
    reg.register(x)
    reg.register(y)

    res = _run(reg.retrieve(
        RetrievalContext(query="q", enabled_channels=("y",))
    ))
    assert y.calls == 1 and x.calls == 0
    assert len(res.chunks) == 1


def test_channels_run_in_parallel_not_sequentially():
    """多条通道必须并行：总耗时 ≈ 单条最大值，而不是四条之和。

    为什么这条值得单测：退化成串行后**功能完全正确**（块一样、顺序一样），
    只是每轮对话慢 1-2 秒。这种回归在功能测试里看不出来，只能靠时间断言。
    """
    reg = ChannelRegistry(default_enabled=["a", "b", "c"])
    for n in ("a", "b", "c"):
        reg.register(StubChannel(n, delay=0.05))

    import time

    t0 = time.perf_counter()
    _ = _run(reg.retrieve(RetrievalContext(query="q")))
    elapsed = time.perf_counter() - t0

    # 串行至少 0.15s；并行约 0.05s。给足余量避免慢机器抖动导致假失败。
    assert elapsed < 0.13, f"疑似串行执行（{elapsed:.3f}s，三条各 0.05s）"


def test_merged_chunks_sorted_by_score_desc():
    """合并后按分数降序：通道顺序是装配细节，不该决定谁进上下文。"""
    reg = ChannelRegistry(default_enabled=["low", "high"])
    reg.register(StubChannel("low", score=0.2))
    reg.register(StubChannel("high", score=0.9))

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    scores = [c.score for c in res.chunks]
    assert scores == sorted(scores, reverse=True)
    assert res.chunks[0].text.startswith("high")


# ══════════════════════ c) 单通道失败不影响其他 ══════════════════════


def test_one_channel_exception_does_not_break_others_and_trace_records_degrade():
    """一条通道抛异常：其余通道照常返回，trace 里记下降级原因。"""
    reg = ChannelRegistry(default_enabled=["good", "bad"])
    good = StubChannel("good", chunks=2)
    bad = StubChannel("bad", boom=RuntimeError("索引损坏"))
    reg.register(good)
    reg.register(bad)

    res = _run(reg.retrieve(RetrievalContext(query="q")))

    # 其余通道的结果必须完整可用
    assert len(res.chunks) == 2
    assert all(c.text.startswith("good") for c in res.chunks)
    # 整轮标记为降级（提示词侧可以据此提示"少了一块上下文"）
    assert res.degraded is True
    assert "bad" in res.degrade_reason

    by_name = {t.channel: t for t in res.trace}
    assert by_name["good"].ok is True and by_name["good"].kept == 2
    assert by_name["bad"].ok is False
    assert by_name["bad"].skip_reason == "error"
    assert "索引损坏" in by_name["bad"].extra["error"]
    # 失败通道的耗时也要有（否则看板上它像是"没跑到"）
    assert by_name["bad"].elapsed_ms >= 0


def test_channel_timeout_degrades_instead_of_hanging_whole_retrieval():
    """挂住的通道超时后降级，而不是把整轮检索拖死。"""
    reg = ChannelRegistry(default_enabled=["slow", "fast"])
    slow = StubChannel("slow", delay=1.0)
    slow.timeout = 0.05  # 单通道超时缩到 50ms
    fast = StubChannel("fast")
    reg.register(slow)
    reg.register(fast)

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert len(res.chunks) == 1  # fast 的块还在
    by_name = {t.channel: t for t in res.trace}
    assert by_name["slow"].ok is False
    assert by_name["slow"].skip_reason == "error"
    assert "timeout" in by_name["slow"].extra["error"]
    assert res.degraded is True


def test_unavailable_channel_is_skipped_with_reason_not_error():
    """.env 没开 / 数据没建 属于"不可用"，不是"故障"——两者要能区分。"""
    reg = ChannelRegistry(default_enabled=["real", "missing"])
    reg.register(StubChannel("real"))
    reg.register(StubChannel("missing", available=False, note="图谱未构建"))

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    by_name = {t.channel: t for t in res.trace}
    assert by_name["missing"].ok is False
    assert by_name["missing"].skip_reason == "unavailable"
    assert by_name["missing"].extra["note"] == "图谱未构建"
    # 不可用不等于降级：这是预期内的配置状态，不该把整轮标记为 degraded
    assert res.degraded is False
    assert len(res.chunks) == 1


def test_channel_returning_empty_is_ok_with_no_candidate_reason():
    """跑了但没货：ok=True + no_candidate，绝不能与"没跑到"混为一谈。"""
    reg = ChannelRegistry(default_enabled=["empty"])
    reg.register(StubChannel("empty", chunks=0))

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    entry = res.trace[0]
    assert entry.ok is True
    assert entry.kept == 0
    assert entry.skip_reason == "no_candidate"
    assert res.degraded is False


# ══════════════════════ d) 持久化与"重启"后仍生效 ══════════════════════


def test_set_enabled_persists_and_survives_registry_rebuild(tmp_path):
    """落盘 + 重建注册表（模拟重启）后启用集合仍是用户选的那个。"""
    cfg = tmp_path / "channels.json"
    reg = ChannelRegistry(config_path=cfg, default_enabled=["a", "b"])
    for n in ("a", "b", "c"):
        reg.register(StubChannel(n))

    assert reg.set_enabled(["c"]) == ["c"]
    assert cfg.exists(), "必须落盘（否则重启即丢失用户选择）"

    raw = json.loads(cfg.read_text(encoding="utf-8"))
    assert raw["enabled"] == ["c"] and raw["version"] == 1

    # 重建 = 重启：default_enabled 故意给不同的值，验证文件优先于默认值
    reborn = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    for n in ("a", "b", "c"):
        reborn.register(StubChannel(n))
    assert reborn.get_enabled() == ["c"]


def test_missing_config_file_seeds_defaults(tmp_path):
    """从未配置过 → 种入默认值（"没配置"不等于"全关"，两者必须区分）。"""
    reg = ChannelRegistry(config_path=tmp_path / "nope.json", default_enabled=["a"])
    reg.register(StubChannel("a"))
    reg.register(StubChannel("b"))
    assert reg.get_enabled() == ["a"]


def test_corrupt_config_file_falls_back_to_defaults(tmp_path):
    """坏文件按"不存在"处理并回落到默认可用状态，不是让整个知识库静默失能。"""
    cfg = tmp_path / "channels.json"
    cfg.write_text("{ this is not json", encoding="utf-8")
    reg = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    reg.register(StubChannel("a"))
    assert reg.get_enabled() == ["a"]


def test_unknown_channel_name_is_rejected_not_silently_dropped(tmp_path):
    """未知通道名必须报错：静默丢弃会让面板显示"已保存"而实际没启用。"""
    reg = ChannelRegistry(config_path=tmp_path / "c.json")
    reg.register(StubChannel("a"))
    with pytest.raises(ValueError, match="未知的知识通道"):
        reg.set_enabled(["a", "typo_channel"])


def test_saved_selection_of_temporarily_absent_channel_is_preserved(tmp_path):
    """通道集合在两次启动间变化时，用户对该通道的选择**不被永久抹掉**。

    场景：用户勾了 compendium → 卸载数据 → 重启（通道仍注册但不可用 / 或装配失败
    未注册）→ 重新装回数据 → 重启。期望恢复用户的选择，而不是被上次启动时的
    过滤结果覆盖成"没勾"。
    """
    cfg = tmp_path / "channels.json"
    cfg.write_text(json.dumps({"version": 1, "enabled": ["a", "ghost"]}),
                   encoding="utf-8")
    reg = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    reg.register(StubChannel("a"))  # ghost 本次未注册
    assert reg.get_enabled() == ["a"]  # 当前归一后只剩 a

    # 下次启动 ghost 回来了 → 用户原选择自动恢复
    reborn = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    reborn.register(StubChannel("a"))
    reborn.register(StubChannel("ghost"))
    assert reborn.get_enabled() == ["a", "ghost"]


# ══════════════════════ e) 空启用集合的明确语义 ══════════════════════


def test_empty_enabled_set_means_all_off_not_fallback_to_default(tmp_path):
    """空集合 = 全部关闭（**刻意不回落默认**）。

    选择理由（也是产品语义，写在这里防后人"优化"成回落）：
        若回落默认，用户点了"全部关闭"后的行为与"从没配置过"完全相同——
        界面显示全关、实际仍在检索。这类"设置看起来生效其实没生效"正是本项目
        反复踩的坑（语音域把 engine 移出 runtime 可写集合就是为了消灭同一类问题）。
        用户要恢复默认，显式勾选回来即可；"想关掉噪声时的确定性"比"少点两次"更重要。
        "从没配置过"由 default_enabled 在启动时种入，所以两者不会被混为一谈。
    """
    cfg = tmp_path / "channels.json"
    reg = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    a, b = StubChannel("a"), StubChannel("b")
    reg.register(a)
    reg.register(b)

    assert reg.set_enabled([]) == []
    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert a.calls == 0 and b.calls == 0
    assert res.chunks == []
    assert [t.skip_reason for t in res.trace] == ["no_channel_enabled"]

    # 落盘的是空数组，且重启后仍是"全关"（不是被默认值覆盖）
    assert json.loads(cfg.read_text(encoding="utf-8"))["enabled"] == []
    reborn = ChannelRegistry(config_path=cfg, default_enabled=["a"])
    reborn.register(StubChannel("a"))
    assert reborn.get_enabled() == []


def test_dispatch_layer_survives_adapter_raising_outside_retrieve():
    """护栏的护栏：适配器自身在 retrieve() 之外出问题（如 enabled() 抛异常），
    调度层必须记降级而不是让整轮 500。"""

    class BrokenChannel(StubChannel):
        def enabled(self) -> bool:
            raise RuntimeError("enabled() 坏了")

    reg = ChannelRegistry(default_enabled=["good", "broken"])
    good = StubChannel("good")
    reg.register(good)
    reg.register(BrokenChannel("broken"))

    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert len(res.chunks) == 1  # good 的结果仍在
    assert res.degraded is True
    by_name = {t.channel: t for t in res.trace}
    assert by_name["broken"].ok is False
    assert by_name["broken"].skip_reason == "dispatch_error"


# ══════════════════════ 协议一致性 ══════════════════════


def test_adapters_satisfy_retriever_port():
    """适配器必须满足 core/types.py 的 RetrieverPort（加通道=实现协议+注册）。"""
    ch = StubChannel("p")
    assert isinstance(ch, RetrieverPort)
    assert ch.name == "p"
    assert ch.enabled() is True
    assert callable(ch.retrieve)


def test_registry_returns_retrieval_result_type():
    """注册表返回的必须是 RetrievalResult（编排器只认这个形状）。"""
    reg = ChannelRegistry(default_enabled=["a"])
    reg.register(StubChannel("a"))
    res = _run(reg.retrieve(RetrievalContext(query="q")))
    assert isinstance(res, RetrievalResult)
    assert all(isinstance(c, RetrievedChunk) for c in res.chunks)


def test_retrieval_context_default_keeps_enabled_channels_none():
    """enabled_channels 默认 None（= 用配置），空元组 = 显式全关。两者不能合并。"""
    assert RetrievalContext(query="q").enabled_channels is None
    reg = ChannelRegistry(default_enabled=["a"])
    a = StubChannel("a")
    reg.register(a)
    res = _run(reg.retrieve(RetrievalContext(query="q", enabled_channels=())))
    assert a.calls == 0
    assert res.chunks == []


# ══════════════════════ API 层（此前 api/knowledge.py 12 条路由零测试）══════════════════════


def test_api_get_channels_returns_frontend_contract(client):
    """GET /api/knowledge/channels：结构与 5 条真实通道都要在。"""
    r = client.get("/api/knowledge/channels")
    assert r.status_code == 200
    data = r.json()

    assert isinstance(data["channels"], list)
    names = [c["name"] for c in data["channels"]]
    # 5 条通道全部注册（顺序=lore_vector 优先，它是唯一永远可用的那条）
    assert names == [
        "lore_vector", "plot_graph", "lore_graph", "compendium", "web"
    ]
    for c in data["channels"]:
        for key in ("name", "label", "kind", "enabled", "available", "note"):
            assert key in c, f"前端契约字段 {key} 缺失"
        assert c["kind"] in CHANNEL_KINDS
    # active 必须是注册集合的子集（不能出现幽灵名）
    assert set(data["active"]) <= set(names)
    # lore_vector 是主链路，任何配置下都应可装配（默认勾选由下面的单元测试守）
    assert next(c for c in data["channels"] if c["name"] == "lore_vector")["available"] is True


def test_default_enabled_channels_excludes_web():
    """默认启用集合：不含 web（联网每轮发真实请求 + 写库，必须用户显式打开）。"""
    from roleplay.core.knowledge.factory import DEFAULT_ENABLED_CHANNELS

    assert "lore_vector" in DEFAULT_ENABLED_CHANNELS
    assert "web" not in DEFAULT_ENABLED_CHANNELS


def test_api_put_channels_applies_and_get_reads_back(client):
    """PUT 后 GET 能读回变化（热切换的核心验收）。"""
    original = client.get("/api/knowledge/channels").json()["active"]
    try:
        r = client.put("/api/knowledge/channels", json={"enabled": ["web"]})
        assert r.status_code == 200
        assert r.json()["active"] == ["web"]

        # GET 立刻能读到（"立即生效"= 下一个请求就按新集合走，不必重启）
        assert client.get("/api/knowledge/channels").json()["active"] == ["web"]
    finally:
        client.put("/api/knowledge/channels", json={"enabled": original})


def test_api_put_unknown_channel_returns_422(client):
    """未知通道名 → 422 且带可读 detail（不是静默丢弃后返回 200）。"""
    r = client.put("/api/knowledge/channels", json={"enabled": ["no_such_channel"]})
    assert r.status_code == 422
    assert "未知的知识通道" in str(r.json())


def test_api_put_empty_disables_all(client):
    """空数组 = 全部关闭（语义由 registry 决定，API 不得擅自回落默认）。"""
    original = client.get("/api/knowledge/channels").json()["active"]
    try:
        r = client.put("/api/knowledge/channels", json={"enabled": []})
        assert r.status_code == 200
        assert r.json()["active"] == []
        assert client.get("/api/knowledge/channels").json()["active"] == []
    finally:
        client.put("/api/knowledge/channels", json={"enabled": original})


def test_api_put_accepts_legacy_single_active_field(client):
    """旧前端提交 {active: "<name>"} 也必须生效（前端已在线上，不能 422）。"""
    original = client.get("/api/knowledge/channels").json()["active"]
    try:
        r = client.put("/api/knowledge/channels", json={"active": "lore_vector"})
        assert r.status_code == 200
        assert r.json()["active"] == ["lore_vector"]
    finally:
        client.put("/api/knowledge/channels", json={"enabled": original})


def test_existing_knowledge_routes_still_work(client):
    """回归护栏：新增 /channels 不得影响既有知识库路由（路径与形状零改动）。"""
    assert client.get("/api/knowledge/stats").status_code == 200
    assert client.get("/api/knowledge/documents?ns=docs").status_code == 200
    assert client.get("/api/knowledge/search?q=test").status_code == 200
    assert client.get("/api/knowledge/plot-graph/stats").status_code == 200
    assert client.get("/api/knowledge/graph/stats").status_code == 200

