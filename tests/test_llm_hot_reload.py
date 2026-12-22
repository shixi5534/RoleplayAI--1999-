"""审查 P1-2：`/api/llm/switch` 的热重载必须到达聊天链路。

缺陷回顾：`/switch` 只做了 `get_settings.cache_clear()` + `_GLOBAL_LLM_CACHE.clear()`。
编排器在启动时通过 `build_llm(s)` 拿到的是**实例引用** `self._llm`，
而 `_resolve_llm` 在请求不带 `req.llm` 时直接返回该实例、不经过工厂。于是：

- QQ 渠道（`req.llm` 为空）永远用启动时的模型和 key；
- 不带 `llm` 字段直接调 `/chat` 的客户端同样不生效；
- 接口却返回「已切换并热重载（QQ 渠道同步生效）」。

修复后编排器持有「取 LLM 的函数」，每轮按最新配置取实例。

本文件锁定：
1. 注入 `llm_factory` 后，无 override 的请求拿到的是**工厂当前**返回的实例；
2. 模拟 /switch（清全局缓存）后，同一编排器实例的下一次请求用上新模型名；
3. 未注入工厂时保持旧行为（直接用注入实例），既有脚本/测试零迁移；
4. 请求级 override 仍然优先生效且需要 aclose。
"""
import pytest

from roleplay.core.llm.mock import MockLLMProvider
from roleplay.core.orchestrator import ChatOrchestrator
from roleplay.models.chat import ChatRequest


class _NamedMock(MockLLMProvider):
    """带可辨识模型名的 mock，便于断言「用的是哪个实例」。"""

    def __init__(self, name: str):
        super().__init__(model=name)


_UNSET = object()


def _build_orch(llm=_UNSET, factory=None) -> ChatOrchestrator:
    boot = _NamedMock("boot-model") if llm is _UNSET else llm
    return ChatOrchestrator(
        llm=boot,
        emotion=object(),  # 未启用情感检测，不会被调用
        rag=object(),
        enable_emotion=False,
        enable_web=False,
        enable_longterm=False,
        session_memory=None,
        llm_factory=factory,
    )


def test_resolve_llm_uses_factory_when_no_override():
    """无 override 的请求必须走工厂取「当前」实例，而不是启动时的实例。"""
    boot = _NamedMock("boot-model")
    current = _NamedMock("switched-model")
    orch = _build_orch(llm=boot, factory=lambda: current)

    llm, needs_aclose = orch._resolve_llm(ChatRequest(session_id="s", message="hi"))
    assert llm is current
    assert needs_aclose is False  # 工厂返回单例，调用方不得 aclose


def test_switch_takes_effect_on_next_request():
    """模拟 /switch：工厂返回的实例变了，同一编排器下一轮就用新实例。

    这正是缺陷的核心场景（QQ 渠道与不带 override 的 /chat）。
    """
    boot = _NamedMock("boot-model")
    box = {"current": boot}
    orch = _build_orch(llm=boot, factory=lambda: box["current"])

    first, _ = orch._resolve_llm(ChatRequest(session_id="s", message="第一轮"))
    assert first.model_name == "boot-model"

    # /api/llm/switch 完成后，全局缓存换成了新实例
    box["current"] = _NamedMock("switched-model")

    second, _ = orch._resolve_llm(ChatRequest(session_id="s", message="第二轮"))
    assert second.model_name == "switched-model", "热重载未到达聊天链路（P1-2 回归）"


def test_no_factory_keeps_legacy_instance_behavior():
    """未注入工厂 → 仍然直接用注入实例（41 个直接传 llm= 的脚本不受影响）。"""
    boot = _NamedMock("boot-model")
    orch = _build_orch(llm=boot, factory=None)
    llm, needs_aclose = orch._resolve_llm(ChatRequest(session_id="s", message="hi"))
    assert llm is boot
    assert needs_aclose is False


def test_factory_failure_falls_back_to_boot_instance():
    """工厂抛错时不能让整轮对话失败，应回退启动实例并记降级。"""
    from roleplay.core import degrade

    degrade.reset()
    try:
        boot = _NamedMock("boot-model")

        def _boom():
            raise RuntimeError("配置损坏")

        orch = _build_orch(llm=boot, factory=_boom)
        llm, _ = orch._resolve_llm(ChatRequest(session_id="s", message="hi"))
        assert llm is boot
        assert degrade.snapshot().get("llm.current", 0) == 1
    finally:
        # 降级计数是进程级全局状态，用例结束必须清掉，
        # 否则会污染其它断言 /health 初始态的用例（实测泄漏到 test_main）。
        degrade.reset()


def test_request_override_still_wins():
    """请求级 override 优先于工厂，且需要 aclose（一次性客户端语义不变）。"""
    from roleplay.models.chat import LLMOverride

    boot = _NamedMock("boot-model")
    orch = _build_orch(llm=boot, factory=lambda: _NamedMock("factory-model"))
    req = ChatRequest(
        session_id="s",
        message="hi",
        llm=LLMOverride(provider="mock", model="override-model"),
    )
    llm, needs_aclose = orch._resolve_llm(req)
    assert llm.model_name == "override-model"
    assert needs_aclose is False  # mock 无连接池


def test_current_llm_none_when_nothing_injected():
    """llm=None 且无工厂：_current_llm 返回 None，_resolve_llm 回退工厂建实例。"""
    orch = _build_orch(llm=None, factory=None)
    assert orch._current_llm() is None
    llm, _ = orch._resolve_llm(ChatRequest(session_id="s", message="hi"))
    assert llm is not None


@pytest.mark.parametrize("name", ["a", "b"])
def test_extractors_follow_factory(name):
    """画像/事件提取器的 LLM 也必须跟随热重载（否则 switch 后仍打旧配置）。"""
    from roleplay.core.knowledge.event_extractor import LLMEventExtractor
    from roleplay.core.knowledge.extractors import LLMProfileExtractor

    old = _NamedMock("old-extractor-model")
    new = _NamedMock("new-extractor-model")
    box = {"current": old}

    prof = LLMProfileExtractor(llm=old, timeout=1.0)
    ev = LLMEventExtractor(llm=old, timeout=1.0)
    for ext in (prof, ev):
        ext.bind_llm_getter(lambda: box["current"])

    box["current"] = new
    assert prof._live_llm() is new
    assert ev._live_llm() is new
