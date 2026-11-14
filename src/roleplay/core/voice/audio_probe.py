"""参考音频的轻量元数据探测（时长/采样率/声道）。

为什么不直接依赖 ffprobe：本项目 `.env` 里 STT 依赖 faster-whisper，
参考音频上传却属于"随时点一下"的交互；为了一个时长去要求用户装 ffmpeg
是不可接受的。WAV 用纯 Python 解析头部（精确、零依赖），其余格式：
1. 有 ffprobe 就用（本机可能有，性能好、支持全格式）；
2. 都没有就返回 0.0（"未知"）——上层把 0 当作"未验证"放行，
   而不是当成 0 秒拒绝。宁可放行一段可能偏短的音频让用户自己听效果，
   也不要因为探测不到就拦住整个克隆流程。

安全边界：解析器只读文件前若干字节，遇到非法/截断头部立即放弃，
不抛异常（探测失败不该阻断上传）。
"""
from __future__ import annotations

import json
import logging
import shutil
import struct
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# 只读文件头：WAV 头几百字节，ffprobe 自己会 seek
_HEAD_BYTES = 128 * 1024


def _wav_duration(data: bytes) -> tuple[float, int, int]:
    """解析 RIFF/WAVE 头，返回 (时长秒, 采样率, 声道数)。失败返回 (0,0,0)。

    支持 PCM/IEEE float 与 WAVE_FORMAT_EXTENSIBLE（后者仅取 SubFormat 前的
    通用字段，byte_rate 依然是有效的，足够算时长）。
    """
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return 0.0, 0, 0
    pos = 12
    sample_rate = 0
    channels = 0
    byte_rate = 0
    data_size = 0
    while pos + 8 <= len(data):
        chunk_id = data[pos:pos + 4]
        (chunk_size,) = struct.unpack_from("<I", data, pos + 4)
        body = pos + 8
        if chunk_id == b"fmt " and body + 16 <= len(data):
            fmt = struct.unpack_from("<HHIIHH", data, body)
            channels = int(fmt[1])
            sample_rate = int(fmt[2])
            byte_rate = int(fmt[3])
        elif chunk_id == b"data":
            data_size = int(chunk_size)
            if byte_rate > 0:
                break
        # chunk_size 可能被写坏成巨大值：用 max 保护，避免 pos 不前进导致死循环
        pos = body + int(chunk_size) + (int(chunk_size) & 1)
        if chunk_size == 0:
            break
    if byte_rate <= 0 or data_size <= 0:
        return 0.0, sample_rate, channels
    return data_size / float(byte_rate), sample_rate, channels


def _ffprobe_duration(path: Path) -> float:
    """有 ffprobe 就用它（mp3/m4a/flac/ogg 等）。找不到/失败返回 0.0。"""
    exe = shutil.which("ffprobe")
    if not exe:
        return 0.0
    try:
        out = subprocess.run(  # noqa: S603 - 固定参数、无 shell、路径来自本模块
            [
                exe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if out.returncode != 0:
            return 0.0
        payload = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
        return float((payload.get("format") or {}).get("duration") or 0.0)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.debug("ffprobe 读取时长失败（%s）：%s", path.name, exc)
        return 0.0


def probe_audio(path: str | Path) -> dict:
    """返回 {"duration_sec", "sample_rate", "channels", "probed_by"}。

    duration_sec=0.0 表示"未知"，不是"零长度"。调用方必须区分这两者。
    """
    p = Path(path)
    info = {"duration_sec": 0.0, "sample_rate": 0, "channels": 0, "probed_by": "none"}
    try:
        with p.open("rb") as fh:
            head = fh.read(_HEAD_BYTES)
    except OSError as exc:
        logger.debug("读取音频头失败：%s", exc)
        return info

    dur, sr, ch = _wav_duration(head)
    if dur > 0:
        info.update(
            duration_sec=round(dur, 2), sample_rate=sr, channels=ch, probed_by="wav-header"
        )
        return info

    dur = _ffprobe_duration(p)
    if dur > 0:
        info.update(duration_sec=round(dur, 2), probed_by="ffprobe")
    return info
