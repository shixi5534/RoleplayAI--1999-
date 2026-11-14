"""MemorySettings —— 记忆与用户画像

分层记忆衰减 / 长期合并 / 会话历史预算 / UserProfile。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .base import SettingsView, setting_field

__all__ = ["MemorySettings"]


@dataclass(frozen=True)
class MemorySettings(SettingsView):
    """本域只描述记忆的**生命周期**，不描述检索通道（那是 RetrievalSettings）。
session_memory_max_chars 也在这里：它是条数上限之外的第二道闸，
属于「记多少」，不属于「对话风格」。"""

    domain: ClassVar[str] = "memory"

    # ---- 分层记忆（长期 / 短期） ----
    memory_decay_lambda: float = setting_field(0.05, ge=0.0, le=1.0)
    memory_retention_days: int = setting_field(60, ge=1, le=3650)
    longterm_consolidate_every: int = setting_field(6, ge=1)
    event_extract_enabled: bool = True  # 结构化事实/事件提取（升级方案 C）；关闭则整段合并

    # ---- 用户画像（UserProfile） ----
    profile_enabled: bool = True  # 总开关
    profile_extract_every: int = setting_field(10, ge=1)
    profile_top_k: int = setting_field(5, ge=1, le=100)
    profile_max_items: int = setting_field(200, ge=1, le=100000)
    profile_llm_timeout: float = setting_field(8.0, gt=0.0)
    profile_synonym_threshold: float = setting_field(0.85, ge=0.0, le=1.0)
    profile_reminder_days: int = setting_field(3, ge=0, le=365)
    profile_namespace: str = "profile"  # 画像命名空间（预留 profile:<uid>）
    enable_session_memory: bool = True  # 跨轮次/跨会话记住对话
    session_memory_dir: str = "./data/sessions"  # 记忆持久化目录
    # 会话历史的**字符预算**（P0-B）——与 SessionMemory 内部条数上限（40 轮/80 条）
    # 并行的第二道闸：条数上限挡不住「单条 MB 级回复」，实测默认 mock 的自我复制
    # 会让 52 轮会话涨到 7.77 亿字符（单次响应 872MB、进程内存 7.3GB）。
    # 取值依据见 session_memory._CHAR_BUDGET：
    #   40 轮 × 每轮 ~3000 字（云端档 max_tokens=2048）≈ 120_000 → 不误伤正常会话；
    #   又比故障量级低 4 个数量级 → 立刻切断膨胀。<=0 表示关闭该闸（仅留条数上限）。
    session_memory_max_chars: int = setting_field(120_000, ge=0, le=100000000)
