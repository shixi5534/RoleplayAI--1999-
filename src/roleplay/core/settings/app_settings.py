"""AppSettings —— 应用级全局配置

进程级开关 + 跨域共享的 LLM 端点身份。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, ClassVar

from .base import SettingsView

__all__ = ["AppSettings"]


@dataclass(frozen=True)
class AppSettings(SettingsView):
    """真正全局的字段放这里，放进任何业务域视图都是错的。

    app_name / debug / cors_origins / static_no_cache / rate_limit_per_minute
        → main.py、响应头中间件、限流装饰器读，不属于任何业务域。
    llm_provider / llm_model / llm_api_key / llm_base_url
        → 实测 5-11 个模块跨域读：compendium_rag 流水线、知识库抽取、
          情感检测的 LLM 兜底、api/llm_config 面板都要同一份端点身份。
          「和谁说话」是全应用共享的事实；「怎么说话」（温度/采样）在 LLMSettings。"""

    domain: ClassVar[str] = "app"

    app_name: str = "RoleplayAI"
    debug: bool = False

    # ---- LLM ----
    llm_provider: Literal["mock", "openai", "deepseek", "ollama"] = "mock"
    llm_model: str = "mock-model"
    llm_api_key: str = ""
    llm_base_url: str = ""
    rate_limit_per_minute: int = 60  # <=0 表示关闭限流
    cors_origins: str = "*"  # 允许跨域的前端源（逗号分隔；* 表示全部，生产应收紧）
    # 本地开发默认禁用前端缓存；生产部署可设 false 恢复浏览器缓存（建议配合版本化资源）
    static_no_cache: bool = True
