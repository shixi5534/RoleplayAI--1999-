"""角色卡文本标准化（**兼容门面**）。

⚠️ 迁移说明（2026-11-14）：
实现已上移到 `roleplay.core.text_norm`。

为什么搬：`models/character.py:13`（数据模型）要 import 它，
形成 `models → core` 的分层倒置——数据模型依赖业务层，会导致改业务时
连 DTO 一起改。而本模块实际只依赖标准库（re），是**纯文本处理**，
天然属于"共享算法层"而不是"业务层"。

本文件保留为 re-export 门面：既有 `from ..core.character_normalizer import ...`
继续生效。新代码请 `from roleplay.core.text_norm import ...`。
"""
from .text_norm import (  # noqa: F401
    LIGHT_FIELDS,
    LIST_FIELDS,
    normalize_card,
    normalize_card_texts,
    normalize_character,
    normalize_character_text,
    normalize_single_line,
)

__all__ = [
    "LIGHT_FIELDS",
    "LIST_FIELDS",
    "normalize_card",
    "normalize_card_texts",
    "normalize_character",
    "normalize_character_text",
    "normalize_single_line",
]