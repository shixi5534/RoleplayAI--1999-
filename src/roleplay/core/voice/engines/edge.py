"""Edge-TTS 引擎：既有 `tts.py` 的薄适配器（**离线兜底适配器**）。

生产配置是 `ENGINE=audio8` + `FALLBACK_EDGE=false`，所以这条路径在生产里
**永不执行**。但它必须原样保留：

> 显存被占 / 推理服务没起时，Edge 是唯一的逃生舱。删了代码就失去降级能力。

因此这里的原则是**逻辑零改动**——参数计算、重试、切段、缓存全部沿用既有
`tts.py` 实现，本类只把冻结的 `SynthRequest` 拆回原有关键字参数。

它在路由中的位置：不再默认参与主决策（见 router.py），只在
"Audio8 不可用"或用户显式选择时被选中。
"""
from __future__ import annotations

import time
from typing import Any

from ....config import Settings
from ..engine import ENGINE_EDGE, SynthRequest, SynthResult, VoiceEngineError


class EdgeEngine:
    """Edge-TTS 适配器：完全复用既有 `tts.synthesize_speech`。

    不改原实现的任何行为（重试/切段/缓存/参数 clamp 全部保留）；
    这里只把 `SynthRequest` 拆回原有关键字参数。
    """

    name = ENGINE_EDGE

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def available(self) -> bool:
        """能否用：后端开关打开 + 包可导入。

        `edge-tts` 是可选依赖，未安装时 `_get_edge_tts()` 会抛 RuntimeError；
        这里只探测、不外抛，让 /voice/capabilities 能如实报告。
        """
        if not getattr(self.settings, "tts_backend_enabled", False):
            return False
        try:
            from ..tts import _get_edge_tts

            _get_edge_tts()
            return True
        except Exception:  # noqa: BLE001 - 任何导入失败都算不可用
            return False

    async def synthesize(self, req: SynthRequest) -> SynthResult:
        from ..tts import synthesize_speech_to_bytes

        started = time.monotonic()
        # 注意：pitch 在这里语义不同。既有实现 pitch 是 **Hz 偏移**（-50~50），
        # 而 SynthRequest.pitch 沿用同一口径（见 router 的换算），
        # 角色卡上的 tts_pitch(0.5~2.0) 倍数在路由层折算成 Hz。
        audio = await synthesize_speech_to_bytes(
            req.text,
            self.settings,
            voice_id=req.voice_id or None,
            speed=req.speed,
            pitch=req.pitch or None,
            volume=round(max(0.0, min(1.0, req.volume)) * 100),
        )
        if not audio:
            raise VoiceEngineError("Edge TTS 返回空音频")
        return SynthResult(
            audio=audio,
            media_type="audio/mpeg",
            engine=self.name,
            voice_id=req.voice_id or self.settings.edge_tts_default_voice,
            params={
                "speed": req.speed,
                "pitch_hz": req.pitch,
                "volume": req.volume,
            },
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    def capabilities(self) -> dict[str, Any]:
        return {
            "engine": self.name,
            "label": "Edge TTS（微软在线，免 GPU）",
            "available": self.available(),
            "requires_gpu": False,
            "cloning": False,
            "native_params": {
                "speed": {"supported": True, "min": 0.5, "max": 2.0},
                # Edge 的 pitch 是 Hz 偏移，不是倍数：如实标注，避免面板做成 0.5~2 滑块
                "pitch": {
                    "supported": True,
                    "unit": "Hz",
                    "min": -50,
                    "max": 50,
                    "note": "音调为 Hz 偏移（非倍率）",
                },
                "volume": {"supported": True, "min": 0.0, "max": 1.0},
            },
            "notes": [
                "音色是服务端固定音色表，不支持零样本克隆",
                "需要联网；离线环境不可用",
            ],
        }
