"""知识通道的端口与描述契约。

为什么单独成文件（而不是塞进 channels/ 里）：
    `ChannelDescriptor` 是**前后端共用的形状**——API 层把 `list_channels()` 的结果
    直接序列化给前端渲染切换控件，前端读 `name / label / kind / enabled / available /
    note` 这六个字段（见 frontend/js/domains/knowledge/kb-api.js 的 getChannels）。
    把形状放在这里，等于把"通道能不能切"这件事的契约与"通道怎么实现"分开：
      · 加第 6 条通道 → 只写 channels/xxx.py + 注册，**不动** API、不动编排器；
      · 前端只认这六个字段 → 后端换实现不必改前端。

为什么复用 core/types.py 的 `RetrieverPort` 而不新定义协议：
    第 1 波已经把 `RetrieverPort`（name / enabled() / async retrieve(ctx)）定在
    `core/types.py`，且 `RetrievalContext` / `RetrievalResult` / `RetrievalTraceEntry`
    都在那里。知识域**再定义一份等价协议**就会立刻出现两套真相：编排器按 A 实现
    鸭子类型检查，注册表按 B 检查，任何一侧加方法都会静默通过 isinstance。
    所以这里只 **re-export**，不重新声明（单一契约来源）。

注意（刻意的克制）：
    本模块**不**出现任何具体检索算法、不 import 具体通道模块。
    `ports.py` 是"形状层"，改动它等于改契约，必须比改实现更谨慎。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 单一契约来源：形状全部来自 core/types.py（零 roleplay.* 依赖的纯类型层）。
# 这里 re-export 是为了让「写一条通道」只需要 import 本模块，不必记住 4 个来源。
from ..types import (
    RetrievalContext,
    RetrievalResult,
    RetrievalTraceEntry,
    RetrievedChunk,
    RetrieverPort,
)

__all__ = [
    # —— 契约（来自 core/types.py）——
    "RetrieverPort",
    "RetrievalContext",
    "RetrievalResult",
    "RetrievalTraceEntry",
    "RetrievedChunk",
    # —— 通道描述（本模块新增）——
    "ChannelDescriptor",
    "CHANNEL_KINDS",
    "KIND_LABELS",
]

#: 通道类别。刻意用**固定的短集合**而不是自由字符串：
#: 前端按 kind 分组渲染（同一类的通道排在一起），自由字符串会让分组随实现漂移。
CHANNEL_KINDS: tuple[str, ...] = ("vector", "graph", "corpus", "web")

#: 类别 → 中文名（前端没有 i18n 层，直接下发可读文案，避免前端硬编码对照表）
KIND_LABELS: dict[str, str] = {
    "vector": "向量检索",
    "graph": "图谱检索",
    "corpus": "原文检索",
    "web": "联网检索",
}


@dataclass(frozen=True)
class ChannelDescriptor:
    """一条知识通道的可渲染描述（API 返回、前端画控件、诊断页核对，三处共用）。

    字段刻意只有六个，每个字段回答一个**用户会问的问题**：

    - ``name``      机器名（PUT 时提交的就是它，改动即破坏已持久化的配置）
    - ``label``     人看的名字（可以随便改，前端只显示）
    - ``kind``      类别（前端据此分组；取值受 :data:`CHANNEL_KINDS` 约束）
    - ``enabled``   **用户当前是否勾选**（= 启用集合里有没有它）
    - ``available`` **这台机器现在能不能跑**（装配失败 / 索引没建 / 开关在 .env 里关着）
    - ``note``      给 ``available is False`` 或"已勾选但跑不起来"配一句人话解释

    为什么 ``enabled`` 与 ``available`` 必须分开：
        这是本设计的核心。两者合成一个布尔值就会出现**二义性 UI**——
        「剧情图谱」默认关闭是配置决定，而「索引没建」是数据决定，
        用户看到灰掉的开关时无从判断该去改 .env 还是去跑 build 脚本。
        分开后：``enabled=True, available=False`` 明确表示"你勾了，但这台机器上跑不起来"，
        ``note`` 给出下一步动作。这类"看起来成功其实没生效"是重构期最难查的缺陷。
    """

    name: str
    label: str
    kind: str = "vector"
    enabled: bool = True
    available: bool = True
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """API 序列化视图（字段名与前端读取的键**逐字一致**，改名即破前端）。"""
        return {
            "name": self.name,
            "label": self.label,
            "kind": self.kind,
            "kind_label": KIND_LABELS.get(self.kind, self.kind),
            "enabled": bool(self.enabled),
            "available": bool(self.available),
            "note": str(self.note or ""),
        }
