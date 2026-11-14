"""ConversationSettings —— 对话体验与提示词

情感/Live2D、复读抑制、两阶段精炼、历史摘要、提示词装配。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, ClassVar

from .base import SettingsView, setting_field

__all__ = ["ConversationSettings"]


@dataclass(frozen=True)
class ConversationSettings(SettingsView):
    """一次对话「长什么样」的开关：22 个字段里几乎全部由 api/deps.py 独占读取，
也就是说它们实质是**对话流水线的特性开关**，不是散落的全局配置。

    emotion_* / live2d_*                    情感检测与形象
    repetition_guard_* / refine_*           复读与出戏兜底
    enable_history_summary 等                上下文溢出
    character_card_path / prompt_config_path 人设与提示词来源
    max_message_length                      入站消息长度（models/chat 也用它校验）"""

    domain: ClassVar[str] = "conversation"

    # ---- 情感 / Live2D ----
    enable_emotion: bool = True
    enable_live2d: bool = False
    live2d_model_path: str = ""  # model3.json 所在目录（相对或绝对）
    live2d_default_model_id: str = "wmz_314701"

    # ---- 情感检测升级（15 类 + LLM/分类器辅助）----
    # auto = LLM 可用(非mock且api_key非空)时 LLM→classifier→keyword；
    #        LLM 不可用且分类器可用时 classifier→keyword；否则 keyword
    emotion_detector: Literal["keyword", "classifier", "llm", "auto"] = "auto"
    emotion_llm_timeout: float = setting_field(8.0, gt=0.0)  # LLM 检测调用超时（秒）
    emotion_confidence_threshold: float = setting_field(0.4, ge=0.0, le=1.0)  # 置信度下限
    emotion_classifier_backend: Literal["hashing", "jina"] = "hashing"  # P1.5 时切 jina
    emotion_jina_model: str = setting_field("jina-embeddings-v2-base-zh", deprecated='零读者：src 与 scripts 均无读者；emotion_classifier_backend 从未切到 jina')

    # ---- 角色卡 / 对话记忆 ----
    character_card_path: str = ""  # 留空则使用内置默认角色卡（无名者）
    prompt_config_path: str = ""  # 全局提示词拼装配置 JSON（留空=默认，输出与改造前一致）

    # ---- 复读抑制（repetition guard，动态负向提示 + 生成后校验） ----
    # 问题：模型会把 mes_example 示范句逐字复现、同一意象连用多轮（用户反馈「复读机」），
    # repetition_penalty（token 级）无法根治整句照抄。
    # 方案（echoproof 思路）：把最近几轮角色说过的话 + 角色卡示例句提取为禁用短语，
    # 注入提示词末尾明令禁止；非流式路径（QQ/POST /chat）生成后命中还会重写重试。
    repetition_guard_enabled: bool = True  # 总开关（关闭后提示词输出与改造前一致）
    repetition_guard_window: int = setting_field(8, ge=1, le=200)  # 统计最近 N 条 assistant 消息
    repetition_guard_max_phrases: int = setting_field(8, ge=1, le=50)  # 每轮最多注入的禁用短语数
    repetition_guard_max_retries: int = setting_field(1, ge=0, le=3)  # 非流式路径重写重试上限

    # ---- 两阶段生成（P2-3，draft + refine） ----
    # 规则重试耗尽仍复读/出戏时，用更低温度按 SELF-CHECK 指令自检重写一次，
    # 精炼稿通过全部校验才采纳。默认关闭（零回归）；开启后仅影响问题回复的延迟。
    refine_enabled: bool = False
    refine_temperature: float = setting_field(0.3, gt=0.0, lt=1.0)  # 精炼稿用低温稳住格式

    # ---- 安全 / 限流 ----
    max_message_length: int = setting_field(4000, ge=1, le=100000)

    # ---- 体验优化（可配置） ----
    enable_dynamic_followups: bool = False  # 由 LLM 动态生成后续追问（默认关闭，用静态兜底）
    enable_history_summary: bool = True  # 对话历史超阈值时自动摘要，避免上下文溢出
    history_summary_threshold: int = setting_field(40, ge=2, le=10000)

    # ---- 群飞粒子指令（murmuration；默认关闭）----
    # 开启后系统提示词末尾会多一段「可插入 ```murmur JSON 块」的输出契约，
    # 前端 murmur-bridge 解析并播放粒子动画。默认关：这段提示词每轮都占
    # token，且会诱导模型输出 JSON，属于需要实测再开的表达通道。
    # 关闭时提示词逐字节零回归，前端也不会收到任何指令。
    murmur_enabled: bool = False
