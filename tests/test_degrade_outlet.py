"""审查 P2-5：降级要有统一出口，`/health` 要能看到计数。

缺陷回顾：`src/` 下 100 多处 `except Exception`，检索通道各自降级本身是对的，
但全部只打一行 warning——没有计数、没有 exc_info、没有汇总。
`:438-442` 注释里记录的「记忆抽取静默失效直到重启」就是这类问题的实例。

本文件锁定 `core/degrade.py` 的契约与 `/health` 的暴露方式。
"""
import logging

import pytest
from fastapi.testclient import TestClient

from roleplay.core import degrade
from roleplay.main import app


@pytest.fixture(autouse=True)
def _clean():
    degrade.reset()
    yield
    degrade.reset()


def test_counts_by_scope():
    log = logging.getLogger("test.degrade")
    for _ in range(3):
        degrade.degrade(log, "plot_graph.retrieve", RuntimeError("x"))
    degrade.degrade(log, "memory.consolidate", ValueError("y"))
    snap = degrade.snapshot()
    assert snap["plot_graph.retrieve"] == 3
    assert snap["memory.consolidate"] == 1
    assert degrade.total() == 4


def test_logs_with_exc_info(caplog):
    """必须带堆栈——否则只知道"失败了"，不知道失败在哪一行。"""
    log = logging.getLogger("test.degrade")
    with caplog.at_level(logging.WARNING):
        try:
            raise RuntimeError("根因在第三层")
        except RuntimeError as exc:
            degrade.degrade(log, "web.search", exc)
    record = caplog.records[-1]
    assert record.exc_info is not None
    assert "web.search" in record.getMessage()


def test_repeated_scope_does_not_flood_logs(caplog):
    """高频降级只计次，不刷屏（每 _LOG_EVERY 次才再打一次）。"""
    log = logging.getLogger("test.degrade")
    with caplog.at_level(logging.WARNING):
        for _ in range(degrade._LOG_EVERY - 1):
            degrade.degrade(log, "channels.supply", RuntimeError("x"))
    assert len(caplog.records) == 1  # 只在第 1 次打印
    assert degrade.snapshot()["channels.supply"] == degrade._LOG_EVERY - 1


def test_always_log_option(caplog):
    log = logging.getLogger("test.degrade")
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            degrade.degrade(log, "critical.path", RuntimeError("x"), always_log=True)
    assert len(caplog.records) == 3


def test_never_raises_even_with_broken_logger():
    """降级出口自身绝不能抛异常——否则局部故障会升级成主链路故障。"""

    class _BrokenLogger:
        def warning(self, *a, **kw):
            raise RuntimeError("logger 坏了")

    degrade.degrade(_BrokenLogger(), "whatever", RuntimeError("x"))  # 不抛
    assert degrade.snapshot()["whatever"] == 1


def test_detail_variant():
    log = logging.getLogger("test.degrade")
    degrade.degrade(log, "channels.dispatch", None, detail="通道 not_mapped")
    assert degrade.snapshot()["channels.dispatch"] == 1


def test_health_exposes_degrade_counts():
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert "degraded" in body and isinstance(body["degraded"], dict)
        assert "degraded_total" in body and isinstance(body["degraded_total"], int)


def test_orchestrator_uses_degrade_not_bare_warning():
    """抽查：编排器的检索降级改走统一出口（不能又退回裸 logger.warning）。"""
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src" / "roleplay" / "core" / "orchestrator.py"
    text = src.read_text(encoding="utf-8")
    for scope in (
        "plot_graph.retrieve",
        "lore_graph.retrieve",
        "compendium.retrieve",
        "memory.consolidate",
        "memory.profile",
        "llm.current",
    ):
        assert f'degrade(logger, "{scope}"' in text, f"{scope} 未接入统一降级出口"
