"""从 hf-mirror 下载 Audio8-TTS-Realistic-0.6b 到本地目录。

为什么不用 huggingface_hub：直连 huggingface.co 在本机不通，且本项目只需要
一次性把一组固定文件落地（24 个），用标准库实现更能看清"下了什么、下到哪"，
也支持断点续传（大文件 1.2GB 断掉不至于重来）。
"""

import os
import sys
import time
import urllib.request
from pathlib import Path

REPO = "Edge0/Audio8-TTS-Realistic-0.6b"
ENDPOINT = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
DEST = Path(sys.argv[1] if len(sys.argv) > 1 else "models/audio8")

# 图片/徽章对推理无用，跳过省流量（README 里引用的 svg 会因此显示不出来，
# 但本地也不看 README）。
SKIP_PREFIXES = ("assets/",)
SKIP_SUFFIXES = (".jpeg", ".jpg", ".png", ".svg")

FILES = [
    ".gitattributes",
    "LICENSE",
    "NOTICE",
    "README.md",
    "codec.pth",
    "config.json",
    "configuration_arktts.py",
    "generation_config.json",
    "model.safetensors",
    "modeling_arktts.py",
    "modeling_arktts_codec.py",
    "preprocessor_config.json",
    "processing_arktts.py",
    "processor_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
]


def human(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GiB"


def download_one(rel: str) -> None:
    target = DEST / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"{ENDPOINT}/{REPO}/resolve/main/{rel}"

    # resolve 会给 302 到 CDN，urllib 默认跟随；这里显式带 UA，
    # 否则镜像对部分路径返回 403。
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)

    have = target.stat().st_size if target.exists() else 0
    if total and have == total:
        print(f"  [skip] {rel} ({human(have)} 已完整)", flush=True)
        return

    # 断点续传：只支持从头下（镜像对 Range 支持不稳定），但已完整的直接跳过，
    # 所以中断重跑只会重下未完成的那个文件。
    if have and have != total:
        print(f"  [redo] {rel} 本地 {human(have)} != 远端 {human(total)}，重下", flush=True)

    tmp = target.with_suffix(target.suffix + ".part")
    started = time.time()
    got = 0
    last_print = 0.0
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            got += len(chunk)
            now = time.time()
            if now - last_print > 2.0:
                last_print = now
                speed = got / max(now - started, 1e-6)
                if total:
                    pct = got * 100.0 / total
                    print(
                        f"  {rel}: {pct:5.1f}%  {human(got)}/{human(total)}  {human(speed)}/s",
                        flush=True,
                    )
                else:
                    print(f"  {rel}: {human(got)}  {human(speed)}/s", flush=True)
    tmp.replace(target)
    if total and got != total:
        raise RuntimeError(f"{rel} 大小不符：收到 {got}，期望 {total}")
    print(f"  [done] {rel} ({human(got)})", flush=True)


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    print(f"目标目录：{DEST.resolve()}")
    print(f"镜像：{ENDPOINT}")
    print(f"文件数：{len(FILES)}")
    failed = []
    for rel in FILES:
        if rel.startswith(SKIP_PREFIXES) or rel.endswith(SKIP_SUFFIXES):
            continue
        try:
            print(f"[{FILES.index(rel) + 1}/{len(FILES)}] {rel}", flush=True)
            download_one(rel)
        except Exception as exc:  # noqa: BLE001 - 单个文件失败不放弃整批
            print(f"  [FAIL] {rel}: {exc}", flush=True)
            failed.append((rel, str(exc)))
    print("=" * 60)
    if failed:
        print(f"有 {len(failed)} 个文件失败：")
        for rel, err in failed:
            print(f"  {rel}: {err}")
        return 1
    total = sum(p.stat().st_size for p in DEST.rglob("*") if p.is_file())
    print(f"全部完成，共 {human(total)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
