"""配置域视图（命名空间层）—— 218 个扁平字段按域切片，让归属显形。

对外只导出一件东西：7 个 frozen dataclass 视图，每个都有
`from_settings(s)`；它们由 `Settings.app / llm / retrieval / memory /
conversation / voice / channel` 属性惰性构造。

这是**加法**，不是迁移：`roleplay.config.Settings` 仍是唯一 env 加载面，
`settings.some_field` 老写法永久可用。迁移节奏由各域自己定，
改成 `settings.voice.xxx` 后语义完全等价。

字段归属表与理由见本目录 README.md。
"""
from __future__ import annotations

from .app_settings import AppSettings
from .base import SettingsView, setting_field
from .channel_settings import ChannelSettings
from .conversation_settings import ConversationSettings
from .llm_settings import LLMSettings
from .memory_settings import MemorySettings
from .retrieval_settings import RetrievalSettings
from .voice_settings import VoiceSettings

#: 域键 → 视图类。Settings 上的同名 property 与 tests 都以此为准，避免两处清单漂移。
DOMAIN_VIEWS: dict[str, type[SettingsView]] = {
    "app": AppSettings,
    "llm": LLMSettings,
    "retrieval": RetrievalSettings,
    "memory": MemorySettings,
    "conversation": ConversationSettings,
    "voice": VoiceSettings,
    "channel": ChannelSettings,
}

__all__ = [
    "SettingsView",
    "setting_field",
    "DOMAIN_VIEWS",
    "AppSettings",
    "LLMSettings",
    "RetrievalSettings",
    "MemorySettings",
    "ConversationSettings",
    "VoiceSettings",
    "ChannelSettings",
]
