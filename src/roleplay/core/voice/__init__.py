"""语音模块：STT/TTS 抽象层。

设计原则：
- 对 config.voice_* 字段提供后端实现
- STT: 本地 faster-whisper 或可扩展云端
- TTS: edge-tts 异步实现
- API 层仅做请求/响应封装，核心逻辑在此

声音中心（Audio8 接入）的模块划分——按「决策 / 调度 / 执行 / 存储」分层，
依赖方向只能是上层认识下层，下层不认识上层：

    service.py   装配 + 参数优先级合并（唯一决策点，对外 API 只在这里）
      ├─ router.py    这次用哪个引擎（声明式规则表，回退链唯一实现）
      ├─ queue.py     单卡串行调度（背压 / 相同请求合并 / 排队打点 / barge-in）
      ├─ pipeline.py  切句 + 原声优先 + 三段打点（不知道引擎细节）
      └─ cache.py     磁盘缓存（按内容寻址 + LRU）
    engine.py    引擎契约（SynthRequest/SynthResult/VoiceEngine）+ 注册表
      └─ engines/audio8.py  本地 GPU 推理（OpenAI 兼容 HTTP，生产主线）
         engines/edge.py    Edge-TTS 薄适配（离线逃生舱，非路由默认路径）
    settings.py  域配置快照（从扁平 Settings 投影，frozen，不回写）
    profiles.py  声音档案 / 克隆参考音频 / 角色绑定的持久化
    clip_store.py / voice_reply.py  游戏原声切片（零 GPU 路径）
"""

# 延迟导入：STT 模块 import 时会设置 CT2/OMP 环境变量并创建线程池，
# 语音功能默认关闭，不应在应用启动时产生这些副作用。
def transcribe_audio(*args, **kwargs):
    from .stt import transcribe_audio as _fn

    return _fn(*args, **kwargs)


def synthesize_speech(*args, **kwargs):
    from .tts import synthesize_speech as _fn

    return _fn(*args, **kwargs)


def build_voice_service(settings=None):
    """构建声音中心服务（轻量：不加载模型，只建 HTTP 客户端与文件索引）。"""
    from .service import VoiceService

    return VoiceService(settings)


__all__ = [
    "transcribe_audio",
    "synthesize_speech",
    "build_voice_service",
]
