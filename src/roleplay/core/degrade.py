"""统一降级出口（审查 P2-5）。

背景：`src/` 下有 100 多处 `except Exception`，检索通道各自降级本身是对的，
但它们全部只打一行 `warning`——没有计数、没有 `exc_info`、没有汇总出口。
`:438-442` 注释里记录的「记忆抽取静默失效直到重启」正是这类问题的实例：
故障发生了，但没有可观测的迹象。

本模块提供一个极简出口：

    from .degrade import degrade
    try:
        ...
    except Exception as exc:
        degrade(logger, "plot_graph.retrieve", exc)

- 每类降级按 `scope` 计数（`:func:`snapshot` 供 `/health` 暴露）；
- 日志带 `exc_info`，堆栈不再丢失；
- 同一 scope 反复失败不会把日志淹没（按首次/每 N 次打印）。

刻意保持零依赖、零异步：降级路径本身绝不能再抛异常。
"""
from __future__ import annotations

import logging
import threading
from collections import Counter

# scope -> 次数。进程级累计，重启归零（够用：降级是「正在发生」的信号）。
_DEGRADED: Counter[str] = Counter()
# scope -> 已打印次数，用于抑制重复日志
_LOGGED: Counter[str] = Counter()
# 每隔这么多次才再打一次完整堆栈，避免高频降级刷屏
_LOG_EVERY = 20
_lock = threading.Lock()


def degrade(
    logger: logging.Logger,
    scope: str,
    exc: BaseException | None = None,
    *,
    detail: str | None = None,
    always_log: bool = False,
) -> None:
    """记录一次降级：计数 + 带堆栈的 warning。

    scope 用点号分层（如 ``plot_graph.retrieve``、``memory.consolidate``），
    便于在 /health 里按子系统查看。

    always_log=True 时每次调用都打日志（用于低频、关键路径）；
    默认只在第 1 次与每 ``_LOG_EVERY`` 次打印，其余只计数。
    """
    try:
        with _lock:
            _DEGRADED[scope] += 1
            _LOGGED[scope] += 1
            n = _DEGRADED[scope]
            should_log = always_log or n == 1 or n % _LOG_EVERY == 0
        if not should_log:
            return
        suffix = f"（累计 {n} 次）" if n > 1 else ""
        if detail:
            logger.warning("%s 降级：%s%s", scope, detail, suffix, exc_info=exc)
        elif exc is not None:
            logger.warning("%s 降级：%s%s", scope, exc, suffix, exc_info=exc)
        else:
            logger.warning("%s 降级%s", scope, suffix)
    except Exception:  # noqa: BLE001
        # 降级出口自身绝不抛异常——否则会把「可恢复的局部故障」升级成主链路故障。
        pass


def snapshot() -> dict[str, int]:
    """当前各类降级计数（供 /health 暴露）。"""
    with _lock:
        return dict(_DEGRADED)


def total() -> int:
    """降级总次数。"""
    with _lock:
        return sum(_DEGRADED.values())


def reset() -> None:
    """测试辅助：清零计数。"""
    with _lock:
        _DEGRADED.clear()
        _LOGGED.clear()
