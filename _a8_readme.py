import urllib.request

for name in ("README.md", "config.json", "generation_config.json", "requirements.txt"):
    url = "https://hf-mirror.com/Edge0/Audio8-TTS-Realistic-0.6b/resolve/main/" + name
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
        print("=" * 70)
        print("FILE:", name, len(data), "chars")
        print("=" * 70)
        print(data)
    except Exception as exc:
        print("=" * 70)
        print("FILE:", name, "FAILED:", exc)
