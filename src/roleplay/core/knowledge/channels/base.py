"""通道适配器基类：只做「接口适配 + 计时 + 降级」，不碰任何检索算法。

分层意图（读这段再改，否则很容易把算法搬进来）：
    `channels/` 下的每个文件都是**包装器**（wrapper / adapter），不是实现。
    原检索算法留在原模块（`plot_graph.py` 2270 行 / `graph_search.py` /
    `compendium_adapter.py` / `vector_store.py`），本包一个字都不改它们。
    适配器只做四件事：
      1. 从 `RetrievalSettings` 取**自己那条通道**的参数（不再散在编排器 53 个参数里）；
      2. 把 `RetrievalContext` 翻译成原实现的调用参数；
      3. 把原实现的返回值包装成 `RetrievalResult` + `RetrievalTraceEntry`；
      4. 把异常/超时收敛成「本通道降级」，不让它向上冒。

为什么"降级"必须写在基类里而不是各通道各写一份：
    编排器原有的 4 条 `_xxx_retrieve` 各自 try-except 一遍（`orchestrator.py:305/331/
    352/675`），加第 5 条通道就要复制第 5 份。复制出来的第 5 份**总会漏一处**
    （漏 logger 或漏 return []），而这类缺陷的表现是"对话正常但少了某块上下文"，
    几乎不可能在验收里被发现。收敛到基类模板后，新通道只能漏写业务逻辑，漏不了护栏。

关于 `enabled()` 的语义（容易被误读，特别说明）：
    本基类的 `enabled()` 回答的是「**当前配置下这条通道能不能参与**」——
    即 .env 开关 + 依赖是否就绪（注册表装配成功、索引文件存在）。
    它**不是**用户的勾选状态。用户勾选（`channels.json` 里的启用集合）由
    :class:`~roleplay.core.knowledge.registry.ChannelRegistry` 持有。
    两者必须分开，否则「用户勾了但机器上跑不起来」会被压成一个灰掉的开关，
    用户无从判断该去改 .env 还是去跑构建脚本（见 `ports.ChannelDescriptor` 注释）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from ..ports import (
    ChannelDescriptor,
    RetrievalContext,
    RetrievalResult,
    RetrievalTraceEntry,
    RetrievedChunk,
)

logger = logging.getLogger(__name__)

#: 单通道默认超时（秒）。为什么要硬上限：注册表是**并行**调用多条通道的，
#: 任一条挂住（联网最长、图 PPR 在超大图上也会长）都会把整轮对话拖到超时。
#: 10s 的依据：plot 层 300 题实测 p95 178ms、lore 图谱 <100ms、compendium 首次
#: 加载约 1-2s（含 11.5MB 图 + npz）。留 5 倍余量后取 10s，正常请求永不触发。
DEFAULT_CHANNEL_TIMEOUT = 10.0


@dataclass
class ChannelOutcome:
    """适配器的原始产出（比 `RetrievalResult` 多一个 candidate 计数）。

    为什么需要 `candidates`：`kept`（最终返回条数）与 `candidates`（过滤前候选数）
    是两个量纲，只有相除才能看出"有货但被截断"。合并成一个数会让看板永远显示
    kept_rate=100%，这正是 `retrieval_trace.py` 反复强调的那个坑。
    """

    chunks: list[RetrievedChunk] = field(default_factory=list)
    candidates: int = 0
    extra: dict = field(default_factory=dict)


def pick(retrieval, name: str, default):
    """从域配置视图取字段；视图为 None 时用模块默认值。

    注意这里**故意不写 `getattr(retrieval, name, default)`**：
    视图给出来的时候字段必须存在，拼错/改名要当场 AttributeError，
    而不是静默变成默认值（`knowledge/factory.py` 那 74 处 getattr 就是这样
    把配置笔误吃掉、变成"这个开关怎么不生效"的）。
    """
    if retrieval is None:
        return default
    return getattr(retrieval, name)


class ChannelAdapter:
    """单条检索通道的适配器基类。

    子类只需：声明 `name/label/kind`、实现 `_retrieve()`、按需覆盖 `enabled()/note()`。
    `retrieve()` 是模板方法，**不要覆盖**——护栏（超时/异常/计时）都在里面。
    """

    #: 机器名：PUT /api/knowledge/channels 提交的就是它，也是 channels.json 里的键。
    #: **改名即破坏已持久化配置**，需要迁移逻辑，别随手改。
    name: str = ""
    #: 人看的名字（前端下拉里显示，可自由改）
    label: str = ""
    #: 类别，取值受 ports.CHANNEL_KINDS 约束（前端按它分组）
    kind: str = "vector"

    def __init__(self, *, timeout: float = DEFAULT_CHANNEL_TIMEOUT, retrieval=None) -> None:
        self.timeout = float(timeout)
        self.retrieval = retrieval

    # ── 状态（子类覆盖）──
    def enabled(self) -> bool:
        """当前配置下这条通道能否参与（.env 开关 + 依赖就绪）。"""
        return True

    def note(self) -> str:
        """`enabled()` 为 False 时给用户看的一句人话（含下一步动作）。"""
        return ""

    def describe(self, *, enabled: bool) -> ChannelDescriptor:
        """生成给前端渲染的描述。`enabled` 由注册表传入（= 用户勾选）。"""
        available = bool(self.enabled())
        return ChannelDescriptor(
            name=self.name,
            label=self.label,
            kind=self.kind,
            enabled=bool(enabled),
            available=available,
            note="" if available else (self.note() or "当前配置下不可用"),
        )

    # ── 业务（子类实现）──
    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        raise NotImplementedError

    # ── 模板方法 ──
    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        """执行本通道检索；任何失败都收敛成本通道的降级记录，不向上抛。"""
        t0 = time.perf_counter()
        if not self.enabled():
            return RetrievalResult(
                trace=[
                    self._entry(
                        ok=False,
                        elapsed_ms=_elapsed_ms(t0),
                        skip_reason="unavailable",
                        extra={"note": self.note()},
                    )
                ]
            )
        try:
            if self.timeout > 0:
                outcome = await asyncio.wait_for(self._retrieve(ctx), timeout=self.timeout)
            else:
                outcome = await self._retrieve(ctx)
        except asyncio.TimeoutError:
            # 注意：asyncio.wait_for 取消的是 await 本身；若内层已 to_thread，
            # 线程里的 CPU 工作会继续跑完（Python 无法强杀线程）。这里只是让
            # **本轮对话**不再等它，代价是该线程仍占用直到自然结束。
            logger.warning("通道 %s 超时（>%.1fs），本轮跳过", self.name, self.timeout)
            return self._degraded(t0, f"timeout after {self.timeout:.1f}s")
        except asyncio.CancelledError:
            raise  # 取消是调用方的意图，不是通道故障，必须原样上抛
        except Exception as exc:  # noqa: BLE001 —— 单通道永不拖垮整轮检索
            logger.warning("通道 %s 检索失败，本轮跳过：%s", self.name, exc)
            return self._degraded(t0, f"{type(exc).__name__}: {exc}")

        chunks = list(getattr(outcome, "chunks", None) or [])
        candidates = int(getattr(outcome, "candidates", 0) or 0) or len(chunks)
        extra = dict(getattr(outcome, "extra", None) or {})
        return RetrievalResult(
            chunks=chunks,
            trace=[
                self._entry(
                    ok=True,
                    elapsed_ms=_elapsed_ms(t0),
                    candidates=candidates,
                    kept=len(chunks),
                    # 命中 0 条不是故障，但要说明"跑了但没货"，否则看板上
                    # "没发生"与"没跑到"长得一样（retrieval_trace.py 的三条硬纪律之一）。
                    skip_reason="" if chunks else "no_candidate",
                    extra=extra,
                )
            ],
        )

    # ── 内部 ──
    def _degraded(self, t0: float, reason: str) -> RetrievalResult:
        return RetrievalResult(
            trace=[
                self._entry(
                    ok=False,
                    elapsed_ms=_elapsed_ms(t0),
                    skip_reason="error",
                    extra={"error": reason},
                )
            ],
            degraded=True,
            degrade_reason=f"{self.name}: {reason}",
        )

    def _entry(
        self,
        *,
        ok: bool,
        elapsed_ms: int,
        candidates: int = 0,
        kept: int = 0,
        skip_reason: str = "",
        extra: dict | None = None,
    ) -> RetrievalTraceEntry:
        return RetrievalTraceEntry(
            channel=self.name,
            ok=ok,
            candidates=candidates,
            kept=kept,
            elapsed_ms=elapsed_ms,
            skip_reason=skip_reason,
            extra=dict(extra or {}),
        )


def _elapsed_ms(t0: float) -> int:
    """.perf_counter 差值 → 毫秒整数（与 retrieval_trace.py 同口径，不混用 time.time）。"""
    return int((time.perf_counter() - t0) * 1000)
