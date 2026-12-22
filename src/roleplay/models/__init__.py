"""数据模型包：API 边界 DTO 与领域模型。"""
from .character import CharacterCard
from .chat import ChatRequest, ChatResponse, EmotionInfo, EmotionLabel

__all__ = [
    "CharacterCard",
    "ChatRequest",
    "ChatResponse",
    "EmotionInfo",
    "EmotionLabel",
]
