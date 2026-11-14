"""A/B 试听对照：同一文本 + 同一参考音频，v1 贪心 vs v2 采样。

零第三方依赖，直接打推理服务 9880（绕开主项目 VoiceService 的缓存）。
默认只发 2 次请求，不额外占显存、不加载模型。

    C:\\audio8\\.venv\\Scripts\\python.exe scripts\\audio8\\_ab_prosody.py
    ... --text "..." --temp 0.3 --top-p 0.9 --top-k 10 --seed 42 --min-frames 0

产物：scripts/audio8/_out/ab_greedy.wav、ab_sampled.wav
"""
from __future__ import annotations

import argparse
import io
import json
import os
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "_out"
REF_AUDIO = ROOT / "data/voice/references/r1a1959e7794eea1.mp3"
PROFILE = ROOT / "data/voice/profiles/p1a1959e77a04dcb.json"
API = os.environ.get("AUDIO8_URL", "http://127.0.0.1:9880/v1/audio/speech")
# 本机设了 HTTP_PROXY 却没有 NO_PROXY，urllib 连 127.0.0.1 也会被塞给代理，
# 表现为莫名其妙的 HTTP 502。显式禁用代理，只走回环。
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 约 130 字符：贴近官方「单次 ≤150 字符」建议，又长到能听出提前收尾
DEFAULT_TEXT = (
    "Good evening. The rain has finally stopped, and the streets are empty again. "
    "I waited here because I thought you might still come back."
)
# 维护者在 issue #38 给的保守参数；README 示例是 0.8 / 0.95 / 50，可自行换
DEFAULT_TEMP, DEFAULT_TOP_P, DEFAULT_TOP_K, DEFAULT_SEED = 0.3, 0.9, 10, 42


def wav_seconds(data: bytes) -> tuple[float, int, int]:
    """读 WAV 头拿时长。标准库 wave 不支持 sf.write 写的 IEEE float WAV。"""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("返回的不是 WAV")
    pos, fmt, data_len = 12, None, None
    while pos + 8 <= len(data):
        cid = data[pos : pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        body = pos + 8
        if cid == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", data, body)
        elif cid == b"data":
            data_len = size
            break
        pos = body + size + (size & 1)
    if fmt is None or data_len is None:
        raise ValueError("WAV 缺 fmt/data 块")
    rate, align, bits = fmt[2], fmt[4], fmt[5]
    return data_len / max(align, 1) / max(rate, 1), rate, bits


def call(payload: dict) -> tuple[bytes, dict, float]:
    req = urllib.request.Request(
        API,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with OPENER.open(req, timeout=300) as resp:
        body = resp.read()
        headers = {k.lower(): v for k, v in resp.headers.items()}
    return body, headers, time.time() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=DEFAULT_TEXT)
    ap.add_argument("--ref-audio", default=str(REF_AUDIO))
    ap.add_argument("--ref-text", default="")
    ap.add_argument("--temp", type=float, default=DEFAULT_TEMP)
    ap.add_argument("--top-p", type=float, default=DEFAULT_TOP_P)
    ap.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--min-frames", type=int, default=0,
                    help="不足这么多帧时禁止 EOS；0=不启用。约 21.5 帧/秒")
    ap.add_argument("--tag", default="",
                    help="输出文件后缀，换参数重跑时避免覆盖上一组（如 --tag wide）")
    args = ap.parse_args()

    ref_text = args.ref_text
    if not ref_text and PROFILE.is_file():
        ref_text = json.loads(PROFILE.read_text(encoding="utf-8")).get("reference_text", "")
    if not Path(args.ref_audio).is_file():
        print("参考音频不存在：%s" % args.ref_audio)
        return 1
    if not ref_text:
        print("缺参考音频逐字转写，用 --ref-text 传（必须与音频逐字一致）")
        return 1

    base = {
        "model": "Audio8-TTS-Realistic-0.6b",
        "input": args.text,
        "response_format": "wav",
        "speed": 1.0,
        "ref_audio": args.ref_audio,
        "ref_text": ref_text,
    }
    cases = {
        "greedy": dict(base, sampling=False),
        "sampled": dict(
            base,
            sampling=True,
            temperature=args.temp,
            top_p=args.top_p,
            top_k=args.top_k,
            seed=args.seed,
            min_frames=args.min_frames,
        ),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    suffix = ("_" + args.tag.strip()) if args.tag.strip() else ""
    print("文本 %d 字符 | 请求 %d 次 -> %s" % (len(args.text), len(cases), API))
    for name, payload in cases.items():
        try:
            body, headers, elapsed = call(payload)
        except urllib.error.HTTPError as exc:
            print("[%s] HTTP %d %s" % (name, exc.code, exc.read()[:300].decode("utf-8", "replace")))
            return 1
        except urllib.error.URLError as exc:
            print("[%s] 连不上推理服务：%s" % (name, exc.reason))
            print("先起服务：C:\\audio8\\.venv\\Scripts\\python.exe scripts\\audio8\\server.py")
            return 1
        path = OUT / ("ab_%s%s.wav" % (name, suffix))
        path.write_bytes(body)
        try:
            sec, rate, bits = wav_seconds(body)
        except ValueError as exc:
            print("[%s] %d B，%s" % (name, len(body), exc))
            return 1
        print(
            "%-8s %9d B  %6.2f s  %d Hz/%d bit  服务端 %s ms  decoding=%s  -> %s"
            % (
                name, len(body), sec, rate, bits,
                headers.get("x-audio8-elapsed-ms", "?"),
                headers.get("x-audio8-decoding", "?"),
                path.name,
            )
        )
    suggest = int(len(args.text) / 15 * 21.5 * 0.7)
    print("\n试听顺序：ab_greedy%s.wav -> ab_sampled%s.wav" % (suffix, suffix))
    print("重点听：句间是否连贯、有没有被提前截断、尾音是否拖长/重复、音量是否衰减。")
    print("若采样版仍偏短，可加 --min-frames %d（按本段文本粗估，21.5 帧/秒）。" % suggest)
    print("注意：面板试听走主项目缓存，A/B 请直接听 _out 下这两个 wav。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
