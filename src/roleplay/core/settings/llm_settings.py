"""LLMSettings —— 采样与生成参数

本地档 / 云端档两套旋钮 + 回复长度硬闸。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .base import SettingsView, setting_field

__all__ = ["LLMSettings"]


@dataclass(frozen=True)
class LLMSettings(SettingsView):
    """只管「怎么生成」，不管「和谁说话」（端点身份在 AppSettings）。

    local 档 = llm_top_p / llm_repetition_penalty / llm_temperature
               （只对 provider=ollama 生效，见 is_local_llm_endpoint）
    cloud 档 = cloud_* 四个（OpenAI / DeepSeek / 自建网关都走这组）
    分流点   = roleplay.config.Settings.llm_profile_for()
    max_tokens_per_reply = 回复长度硬闸，端点被判为本地时取代
                           cloud_max_tokens_per_reply。

注意：本域的 local/cloud 参数**只经由 llm_profile_for 被间接读取**，
所以 AST 扫描会把它们标成 0 个读者——它们是活的，别当成死配置删掉。"""

    domain: ClassVar[str] = "llm"

    llm_temperature: float = setting_field(0.8, ge=0.0, le=2.0)
    # ---- 采样参数（角色扮演质量的关键旋钮）----
    # top_p：行业共识 0.9-0.95 过滤低概率废词。
    llm_top_p: float = setting_field(0.92, ge=0.0, le=1.0)
    # repetition_penalty：抑制"复读/照背 few-shot 原句/口头禅"。
    # 共识区间 1.05-1.15；**>1.2 为禁区**（会连角色名这类正常重复一起回避）。
    llm_repetition_penalty: float = setting_field(1.10, ge=1.0, le=2.0)

    # ---- LLM 采样参数分流：非本地（OpenAI / 自由模型）档 ----
    # 检测见 is_local_llm_endpoint()：**只有 provider=ollama 算本地**；
    # 本机地址上的网关/代理（如 127.0.0.1:7863）也算非本地，走本组。
    # 本地档 = 上面那四个本地适配值（原样保留，不受本组影响）。
    # 非本地档取值参考主流开源客户端（NextChat / LobeChat / SillyTavern）的云端默认：
    # max_tokens 2048、top_p 0.95、temperature 0.8。
    # repetition_penalty 默认 None = **不发送该字段**（标准 OpenAI 接口不认它，
    # 已有的 1.10 只对 Ollama / vLLM 这类端点有意义）。
    cloud_max_tokens_per_reply: int = setting_field(2048, ge=1, le=1000000)
    cloud_llm_top_p: float = setting_field(0.95, ge=0.0, le=1.0)
    cloud_llm_repetition_penalty: float | None = None
    cloud_llm_temperature: float = setting_field(0.8, ge=0.0, le=2.0)
    ollama_base_url: str = ""  # 留空则用 llm_base_url 或默认 http://localhost:11434
    # 回复长度硬闸（无 .env 覆盖时的默认值）。
    # 中文按约 1.5 字/token 换算：最坏可接受 = 6 条 × 40 字 = 240 字 ≈ 160 token，
    # 再留 50% 余量 → 240 token（≈360 字）。过长会让模型退回长篇说教/跑题，
    # 是角色扮演自然度的常见杀手。换模型或换语种时需按实际字/token 比重新校准。
    max_tokens_per_reply: int = setting_field(240, ge=1, le=1000000)
