"""Audio8 推理服务的本地进程托管（可选，面板"启动/停止"按钮用）。

为什么由主程序托管而不是让用户自己开终端：
Audio8 必须跑在**独立** Python 3.11 环境（主项目是 3.13，依赖冲突且主进程
torch 是 CPU 版）。让用户记住一长串 conda/venv 激活命令是体验灾难，
而面板"启动引擎"按钮点一下就该起来。

安全与边界（刻意保守）：
- 只跑 `voice_audio8_command` 里配置的命令，不接受来自 HTTP 的任何命令串
  （否则这就是一个远程代码执行接口）。
- 只允许 http://127.0.0.1 / localhost 的推理地址配合托管；防把没鉴权的推理
  服务暴露到局域网——模型服务的请求体里可能带用户上传的声纹参考音频。
- 进程输出落 data/voice/audio8.log（滚动上限），不吞日志，出问题有据可查。
- 本进程退出时尽力终止子进程；但**不**假装能保证（用户可能直接 kill -9 主进程），
  所以 status 里如实报告 pid 是否仍存活。
"""
from __future__ import annotations

import asyncio
import logging
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_LOG_MAX_BYTES = 4 * 1024 * 1024
# 只认真正的回环主机名。**不能**把 0.0.0.0 放进来：服务端绑 0.0.0.0 意味着
# 监听所有网卡，而本守卫存在的理由正是"别把无鉴权的推理服务暴露到局域网"。
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class Audio8Process:
    """托管一个外部 Audio8 推理进程。单实例：重复 start 返回已有进程状态。"""

    def __init__(self, settings, log_dir: Path) -> None:
        self.settings = settings
        self.log_dir = Path(log_dir)
        self._proc: subprocess.Popen | None = None
        self._started_at: float = 0.0

    # ── 配置 ──
    @property
    def command(self) -> str:
        return (getattr(self.settings, "voice_audio8_command", "") or "").strip()

    @property
    def workdir(self) -> str:
        return (getattr(self.settings, "voice_audio8_workdir", "") or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.command)

    def _loopback_guard(self) -> tuple[bool, str]:
        """托管场景要求推理地址是本机回环。

        理由：主程序把本机文件路径直接塞进请求体（ref_mode=path），且推理服务
        通常无鉴权。若它是局域网可达的，等于把"读取本机文件 + 用别人声纹合成"
        的能力开放给同网段所有人。
        """
        base = (getattr(self.settings, "voice_audio8_base_url", "") or "").strip()
        if not base:
            return False, "未配置 ROLEPLAY_VOICE_AUDIO8_BASE_URL"
        lowered = base.lower()
        host_part = lowered.split("://", 1)[-1].split("/", 1)[0]
        # IPv6 字面量写成 http://[::1]:9880，方括号不是 host 的一部分：
        # 不脱括号 "::1" 永远匹配不上，合法回环会被误判成跨机部署而拒绝。
        if host_part.startswith("["):
            host_part = host_part[1:].split("]", 1)[0]
        else:
            # 去端口再比：必须整体等于回环主机名，不能用 startswith——
            # `127.0.0.1.evil.com` 也以 "127.0.0.1" 开头，那是外部域名。
            host_part = host_part.rsplit(":", 1)[0] if ":" in host_part else host_part
        if host_part in _LOOPBACK_HOSTS:
            return True, ""
        return False, (
            f"托管启动要求推理服务在本机回环（当前 {base}）。"
            "跨机部署请手动启动推理服务，本页仅做状态检测。"
        )

    # ── 状态 ──
    def status(self) -> dict[str, Any]:
        alive = self._proc is not None and self._proc.poll() is None
        exit_code = None if self._proc is None else self._proc.poll()
        return {
            "managed": self._proc is not None,
            "running": alive,
            "pid": self._proc.pid if self._proc is not None else None,
            "exit_code": exit_code,
            "uptime_sec": (
                round(time.monotonic() - self._started_at, 1) if alive and self._started_at else 0.0
            ),
            "configured": self.configured,
            "command": self.command,
            "workdir": self.workdir,
            "log_path": str(self._log_path()) if self.configured else "",
        }

    def _log_path(self) -> Path:
        return self.log_dir / "audio8.log"

    # ── 控制 ──
    def start(self) -> dict[str, Any]:
        """启动推理服务。返回结构化结果（不抛：面板要能显示原因）。"""
        if not self.configured:
            return {
                "ok": False,
                "detail": (
                    "未配置启动命令。请在 .env 设置 ROLEPLAY_VOICE_AUDIO8_COMMAND"
                    "（例如独立 Python 3.11 环境的启动脚本），或手动启动推理服务。"
                ),
                **self.status(),
            }
        guard_ok, guard_msg = self._loopback_guard()
        if not guard_ok:
            return {"ok": False, "detail": guard_msg, **self.status()}
        if self._proc is not None and self._proc.poll() is None:
            return {"ok": True, "detail": "已在运行", **self.status()}

        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log_path = self._log_path()
            # 滚动：不截断前先改名，保留上一轮日志用于排查启动失败
            if log_path.is_file() and log_path.stat().st_size > _LOG_MAX_BYTES:
                try:
                    log_path.replace(log_path.with_suffix(".log.1"))
                except OSError:
                    pass
            log_fh = log_path.open("ab")
        except OSError as exc:
            return {"ok": False, "detail": f"无法创建日志文件：{exc}", **self.status()}

        # Windows 上 shlex.split(posix=False) 保留引号，需按平台分支
        args = shlex.split(self.command, posix=(os.name != "nt"))
        cwd = self.workdir or None
        if cwd and not Path(cwd).is_dir():
            log_fh.close()
            return {"ok": False, "detail": f"工作目录不存在：{cwd}", **self.status()}
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")  # 否则日志块缓冲，出问题看不到最后几行
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - 命令来自本地配置，非 HTTP 输入
                args,
                cwd=cwd,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=(os.name != "nt"),
            )
        except (OSError, ValueError) as exc:
            log_fh.close()
            self._proc = None
            return {"ok": False, "detail": f"启动失败：{exc}", **self.status()}
        finally:
            # 父进程不持有句柄：子进程自己继承，父侧关闭避免句柄泄漏
            try:
                log_fh.close()
            except OSError:
                pass

        self._started_at = time.monotonic()
        logger.info("声音中心：已启动 Audio8 推理服务 pid=%s", self._proc.pid)
        return {
            "ok": True,
            "detail": f"已启动（pid {self._proc.pid}），首次加载模型可能需要数十秒",
            **self.status(),
        }

    async def stop(self, *, wait_sec: float = 15.0) -> dict[str, Any]:
        """停止由本进程托管的推理服务。不碰非托管进程。"""
        if self._proc is None:
            return {"ok": True, "detail": "未托管进程（无需停止）", **self.status()}
        proc = self._proc
        if proc.poll() is not None:
            self._proc = None
            return {"ok": True, "detail": "进程已退出", **self.status()}
        try:
            proc.terminate()  # 先礼后兵：让服务端有机会释放显存
        except OSError as exc:
            return {"ok": False, "detail": f"发送终止信号失败：{exc}", **self.status()}
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self._proc = None
                return {"ok": True, "detail": "已停止", **self.status()}
            await asyncio.sleep(0.2)
        try:
            proc.kill()
        except OSError:
            pass
        # kill 后仍给一点时间回收，避免僵尸
        for _ in range(25):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        self._proc = None
        return {
            "ok": True,
            "detail": "优雅退出超时，已强制终止",
            **self.status(),
        }

    def rusage_note(self) -> str:
        """给诊断页的一句人话提示（显存占用需用户用 nvidia-smi 看，本进程读不到）。"""
        if not self.configured:
            return "未配置托管命令；推理服务需手动启动"
        if self._proc is None:
            return "未托管（推理服务需手动启动）"
        code = self._proc.poll()
        if code is None:
            return f"托管中 pid={self._proc.pid}"
        return f"进程已退出（code={code}），请查看日志"
