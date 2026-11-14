"""ChannelSettings —— 外部渠道

QQ（NapCatQQ / OneBot v11）连接与准入。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .base import SettingsView

__all__ = ["ChannelSettings"]


@dataclass(frozen=True)
class ChannelSettings(SettingsView):
    """渠道层只回答「消息从哪来、谁可以说话」，不回答「怎么回」。
大脑（人设/RAG/情感/记忆）全部复用，所以本域没有一条检索或生成参数。

qq_allow_from / qq_admin_uin / qq_group_at_only 是**准入**配置，
改动等于安全边界变更，改前先看 docs/qq/。"""

    domain: ClassVar[str] = "channel"

    # ---- QQ 渠道（NapCatQQ / OneBot v11） ----
    # 让一个 QQ 号（建议小号）通过 NapCat 协议端登录，把消息转成 OneBot v11
    # 交给本服务处理，回复再发回 QQ。大脑（人设/RAG/情感/记忆）全部复用。
    qq_enabled: bool = False  # 总开关（默认关，不影响现有功能）
    qq_napcat_ws_url: str = "ws://127.0.0.1:3001"  # NapCat 正向 OneBot v11 WebSocket 地址
    qq_ws_token: str = ""  # OneBot WebSocket 鉴权 token（NapCat 配置一致；空=不鉴权）
    qq_bot_uin: str = ""  # 机器人 QQ 号（空则启动时用 get_login_info 自动获取）
    qq_admin_uin: str = ""  # 管理员 QQ 号（指令权限校验；空=不限制）
    qq_character_id: str = ""  # QQ 上默认扮演的角色 id（空=当前激活角色）
    qq_group_at_only: bool = True  # 群内仅当被 @机器人 时才回复（避免扰群）
    qq_command_prefix: str = "!"  # 指令前缀（!clear / !help / !char）
    qq_allow_from: str = ""  # 私聊白名单 QQ 号（逗号分隔；空=允许所有人）
