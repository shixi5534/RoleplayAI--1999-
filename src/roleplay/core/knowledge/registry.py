"""通道注册表：启用集合 + 并行调度 + 降级汇总 + 热切换持久化。

本模块是「知识库可切换」的落点。它回答四个问题，每个都在下面有独立小节：
    1. 有哪些通道？（register / list_channels）
    2. 哪些被勾选？（set_enabled / get_enabled，落盘 data/knowledge/channels.json）
    3. 一次检索怎么跑？（retrieve：并行、单通道失败不影响其他）
    4. 用户改了勾选什么时候生效？（**立即**，进程内即时生效且跨重启保留）

为什么注册表不 import 任何具体通道实现：
    注册表只认 `ChannelAdapter` 契约。具体通道由 `factory.build_channel_registry`
    装配后注入——这条边界让「加第 5 条通道」变成**新增一个文件 + 一处装配**，
    不改编排器（原状：改编排器 + 53 参数装配点 + 配置）。
    顺带满足架构守卫 `knowledge-no-infra`：注册表连 `vector_store` 都不用 import。

关于并行（`asyncio.gather`，不是串行）：
    四路检索相互独立、只读。串行总耗时是四条之和（联网最慢，常 1-3s），
    并行是四条的最大值。原编排器已经并行（`_gather_context` 里 6 个 task），
    改成注册表后**不能退化成串行**——那会让每次对话慢 1-2 秒，而这种回归
    在功能测试里完全看不出来（回复仍然正确，只是慢）。

关于"单通道失败不影响其他"：
    `gather(return_exceptions=True)` + 适配器内部的 try-except 是两道独立防线。
    适配器层已经会兜住业务异常并返回降级结果；这里再兜一层是防**适配器自身**
    （构造错、`enabled()` 抛异常、非预期返回类型）出问题。这种"护栏的护栏"
    在检索链路上是刻意的重复——检索失败必须表现为"少一块上下文"，不能是 500。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..types import RetrievalContext, RetrievalResult, RetrievalTraceEntry
from .ports import ChannelDescriptor
from .channels.base import ChannelAdapter

logger = logging.getLogger(__name__)

#: 配置文件名（相对 knowledge_dir）。与语音域 `data/voice/runtime.json` 同思路：
#: 运行期可改、跨重启保留、**.env 仍可覆盖默认值**。
CHANNELS_FILENAME = "channels.json"


@dataclass
class _State:
    """落盘内容（版本化：将来改形状时能识别旧文件而不是静默误解）。"""

    version: int = 1
    enabled: list[str] | None = None


class ChannelRegistry:
    """知识通道注册表（进程内单例，挂在 KnowledgeServices / app.state 上）。"""

    def __init__(self, *, config_path: str | Path | None = None,
                 default_enabled: list[str] | None = None) -> None:
        self._channels: dict[str, ChannelAdapter] = {}
        self._order: list[str] = []
        self._config_path = Path(config_path) if config_path else None
        # 默认启用集合：只在**从未写过配置文件**时使用（首次启动的种子）。
        # 用 list 复制，避免调用方后续 mutation 污染注册表。
        self._default_enabled: list[str] = list(default_enabled or [])
        self._enabled: list[str] = self._load_enabled()

    # ══════════════ 注册 ══════════════
    def register(self, channel: ChannelAdapter) -> None:
        """注册一条通道。重复注册同名通道时**后注册者覆盖**并告警。

        为什么允许覆盖而不抛异常：装配代码可能被调两次（app.state 缓存失效后
        重建），抛异常会让重建路径整体失败；覆盖 + 告警既能自愈又留痕。
        """
        name = str(getattr(channel, "name", "") or "").strip()
        if not name:
            raise ValueError("通道必须声明非空 name")
        if name in self._channels:
            logger.warning("通道 %s 重复注册，后注册者覆盖", name)
        else:
            self._order.append(name)
        self._channels[name] = channel

    def get(self, name: str) -> ChannelAdapter | None:
        return self._channels.get(name)

    def names(self) -> list[str]:
        """全部已注册通道名（声明顺序，前端下拉顺序稳定）。"""
        return list(self._order)

    # ══════════════ 列表 / 启用集合 ══════════════
    def list_channels(self) -> list[ChannelDescriptor]:
        """全部通道描述（含每条的 available 与 note），顺序 = 注册顺序。"""
        enabled = set(self._enabled)
        return [
            self._channels[n].describe(enabled=n in enabled) for n in self._order
        ]

    def get_enabled(self) -> list[str]:
        """当前启用集合（按注册顺序归一，避免落盘顺序抖动导致前端反复重渲染）。"""
        enabled = set(self._enabled)
        return [n for n in self._order if n in enabled]

    def apply_default_if_unset(self, names: list[str]) -> None:
        """仅当**用户从未做过选择**时种入默认勾选。

        为什么必须在全部通道注册完之后调用：默认勾选要按 available() 计算，
        而 available() 依赖适配器持有的 registry 是否装配成功。实测踩到过：
        `ROLEPLAY_PLOT_GRAPH_ENABLED=false` 时 plot_graph 未装配（available=False），
        若仍预勾它，面板显示"已勾选但不可用"——用户看到自相矛盾的状态，
        既不知道改 .env 还是跑构建脚本。

        为什么必须"用户没选过"才种：config_path 已存在说明用户点过保存，
        此时任何自动改动都会让"我明明全关了、重启又开了"变成现实——
        这正是语音域把 engine 移出 runtime 可写集合要消灭的同类问题。
        """
        if self._config_path is not None and self._config_path.exists():
            return
        keep = set(n for n in names if n)
        self._enabled = [n for n in self._order if n in keep]
        self._default_enabled = list(self._enabled)

    def set_enabled(self, names: list[str]) -> list[str]:
        """写入启用集合并落盘。**立即生效**：后续 `retrieve()` 立刻按新集合跑。

        校验策略（刻意严格）：
          · 未知通道名 → 抛 ValueError。静默丢弃会让前端显示"已保存"而实际没启用，
            用户要过很久才发现某个通道从来没跑过。
          · 空集合 → **允许**（= 显式全关，见 `retrieve()` 的说明）。
        """
        wanted = [str(n).strip() for n in (names or []) if str(n).strip()]
        unknown = [n for n in wanted if n not in self._channels]
        if unknown:
            raise ValueError(
                f"未知的知识通道：{', '.join(unknown)}；"
                f"可选：{', '.join(self._order) or '(无已注册通道)'}"
            )
        # 去重 + 按注册顺序归一：集合语义，顺序不该由前端提交顺序决定
        keep = set(wanted)
        self._enabled = [n for n in self._order if n in keep]
        self._save_enabled()
        return self.get_enabled()

    # ══════════════ 检索 ══════════════
    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        """按启用集合并行调用各通道，合并 chunks 并汇总 trace。

        通道选择的三层优先级（与 `RetrievalContext` 的注释一致，不要合并语义）：
          1. `ctx.enabled_channels is not None` → **本次请求显式指定**（含空元组=全关）。
             这是"本轮联网"这类单轮开关的落点，必须能压过持久化配置。
          2. 否则用注册表的启用集合（= 用户在面板里勾的，已落盘）。
          3. 注册表启用集合为空（用户全关 or 从未配置）→ **什么都不跑**，见下。

        空启用集合为什么选择"全关"而不是"回落默认"：
            这是刻意的产品语义。若回落默认，用户点了"全部关闭"后行为与"从没配置过"
            完全一样——界面显示全关、实际仍检索，这类"设置看起来生效其实没生效"
            正是本项目反复踩的坑（语音域 runtime.json 的 engine 键就是为了消灭它才
            被移出可写集合）。用户要恢复默认，显式勾选回来即可；而"想关掉噪声时的
            确定性"比"少点两次"更重要。
            区别对待的是**从未配置过**：那种情况由 `default_enabled` 在启动时
            种入启用集合（见 `_load_enabled`），所以"没配置"不会等于"全关"。
        """
        if ctx.enabled_channels is not None:
            wanted = [n for n in ctx.enabled_channels if n in self._channels]
        else:
            wanted = self.get_enabled()

        # 保持注册顺序（与 list_channels 一致），便于 trace 稳定可 diff
        ordered = [n for n in self._order if n in set(wanted)]
        if not ordered:
            return RetrievalResult(
                trace=[
                    RetrievalTraceEntry(
                        channel="registry", ok=True, skip_reason="no_channel_enabled",
                        extra={"registered": len(self._order)},
                    )
                ]
            )

        results = await asyncio.gather(
            *(self._retrieve_one(self._channels[n], ctx) for n in ordered),
            return_exceptions=True,
        )

        merged = RetrievalResult()
        degraded: list[str] = []
        for name, res in zip(ordered, results):
            if isinstance(res, BaseException):  # 适配器自身炸了（护栏的护栏）
                logger.warning("通道 %s 调度层异常，记录降级：%s", name, res)
                merged.trace.append(
                    RetrievalTraceEntry(
                        channel=name, ok=False, skip_reason="dispatch_error",
                        extra={"error": f"{type(res).__name__}: {res}"},
                    )
                )
                degraded.append(name)
                continue
            merged.trace.extend(res.trace)
            merged.extend(res.chunks)
            if res.degraded:
                degraded.append(name)
                if not merged.degrade_reason:
                    merged.degrade_reason = res.degrade_reason

        if degraded:
            merged.degraded = True
            if not merged.degrade_reason:
                merged.degrade_reason = "降级通道：" + ", ".join(degraded)
        # 按分数降序合并：各通道分数量纲不同，但"高分为先"比"通道顺序决定一切"
        # 更接近用户预期（通道顺序是装配细节，不该决定谁能进上下文）。
        merged.chunks.sort(key=lambda c: float(getattr(c, "score", 0.0) or 0.0), reverse=True)
        return merged

    async def _retrieve_one(self, channel: ChannelAdapter, ctx: RetrievalContext):
        return await channel.retrieve(ctx)

    # ══════════════ 持久化 ══════════════
    def _load_enabled(self) -> list[str]:
        """读落盘启用集合；文件缺失/损坏 → 用 default_enabled（**不是全关**）。

        区分「文件不存在」与「文件里写了空数组」是关键：
          · 不存在 → 首次启动，种入默认值（用户没做过选择）；
          · 空数组 → 用户明确关掉了全部，必须尊重（见 retrieve() 的说明）。
        文件损坏（JSON 错 / 形状不对）按"不存在"处理并告警：宁可回到默认可用状态，
        也不要因为一个坏文件让整个知识库静默失能。
        """
        if self._config_path is None:
            return [n for n in self._default_enabled]
        try:
            raw = json.loads(self._config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [n for n in self._default_enabled]
        except (OSError, ValueError) as exc:
            logger.warning("知识通道配置读取失败，回落默认：%s", exc)
            return [n for n in self._default_enabled]
        if not isinstance(raw, dict):
            logger.warning("知识通道配置形状异常（非对象），回落默认")
            return [n for n in self._default_enabled]
        enabled = raw.get("enabled")
        if enabled is None:
            return [n for n in self._default_enabled]
        if not isinstance(enabled, list):
            logger.warning("知识通道配置 enabled 非数组，回落默认")
            return [n for n in self._default_enabled]
        # 这里**不**过滤未知通道名：通道集合可能在两次启动之间变化
        # （新装了 compendium 数据、或临时关闭了某条）。保留原值，让 get_enabled()
        # 按当前注册表归一 —— 于是通道重新可用时用户的上次选择自动恢复，
        # 而不是被上次启动时的过滤结果永久抹掉。
        return [str(n) for n in enabled if str(n).strip()]

    def _save_enabled(self) -> None:
        """原子落盘（写 tmp 再 replace）。失败只告警：内存态已生效，不该因磁盘问题失败。

        为什么不失败就报错：这是"用户体验配置"，磁盘写不进去（只读挂载/权限）时
        本次会话内设置仍应生效，只是重启后丢。这比"点保存报 500 且设置也没生效"
        好得多——后者会让用户以为整个功能坏了。
        """
        if self._config_path is None:
            return
        payload = {"version": 1, "enabled": list(self._enabled)}
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=CHANNELS_FILENAME + ".", suffix=".tmp",
                dir=str(self._config_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                os.replace(tmp_name, self._config_path)
            except BaseException:
                # replace 失败时清掉临时文件，避免目录里堆 .tmp 残渣
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            logger.warning("知识通道配置写入失败（本次会话内仍生效）：%s", exc)

    # ══════════════ 诊断 ══════════════
    def describe(self) -> dict:
        """GET /api/knowledge/channels 的载荷（形状由前端契约锁定，见 ports 注释）。"""
        return {
            "channels": [d.to_dict() for d in self.list_channels()],
            # `active` 同时给数组：前端 1.0 读 `data.active`（字符串，单通道下拉），
            # 新前端可读 `active` 数组做多选。保持数组是因为本设计是**多选**语义，
            # 给字符串会逼出一个"谁是主通道"的伪概念。
            "active": self.get_enabled(),
        }
