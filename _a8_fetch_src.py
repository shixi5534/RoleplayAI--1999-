import urllib.request
from pathlib import Path

out = Path("_a8_src")
out.mkdir(exist_ok=True)
for name in ("modeling_arktts.py", "processing_arktts.py", "modeling_arktts_codec.py", "configuration_arktts.py"):
    url = "https://hf-mirror.com/Edge0/Audio8-TTS-Realistic-0.6b/resolve/main/" + name
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=60).read()
    (out / name).write_bytes(data)
    print(name, len(data))
