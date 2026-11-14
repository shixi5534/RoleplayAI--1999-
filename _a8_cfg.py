import urllib.request

files = [
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "processor_config.json",
]
for name in files:
    url = "https://hf-mirror.com/Edge0/Audio8-TTS-Realistic-0.6b/resolve/main/" + name
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
    print("=" * 60)
    print(name)
    print("=" * 60)
    print(data)
