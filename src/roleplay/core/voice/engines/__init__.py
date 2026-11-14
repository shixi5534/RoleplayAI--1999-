"""TTS 引擎实现集合。

`engine.py` 保留契约（`SynthRequest` / `SynthResult` / `VoiceEngine` / 错误类型）
与注册表，具体引擎实现拆到本包：

- `audio8.py` —— 本地 GPU 推理服务（OpenAI 兼容 HTTP），生产主线
- `edge.py`   —— Edge-TTS 薄适配，**离线兜底适配器**

为什么拆：两个引擎的失败语义、依赖、资源占用完全不同（一个要显存要网络、
一个要联网不要显存）。放在同一个 591 行文件里时，"改 Audio8 的重试策略"
必须先读通 Edge 的适配细节，风险与收益不成比例。

注意 `engine.py` 仍做兼容 re-export：既有调用方（tests、api 层）的
`from roleplay.core.voice.engine import Audio8Engine` 继续可用。
"""
from __future__ import annotations

__all__ = ["Audio8Engine", "EdgeEngine"]


def __getattr__(name: str):
    """惰性导出（PEP 562）。

    为何惰性：本包的两个模块都要 import `engine.py` 里的契约，而 `engine.py`
    又要能 re-export 这两个类。模块级互相 import 会成环，惰性导出用极小的
    代价打破它，且不改变任何调用方的 import 写法。
    """
    if name == "Audio8Engine":
        from .audio8 import Audio8Engine

        return Audio8Engine
    if name == "EdgeEngine":
        from .edge import EdgeEngine

        return EdgeEngine
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
