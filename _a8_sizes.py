import json
import urllib.request

req = urllib.request.Request(
    "https://hf-mirror.com/api/models/Edge0/Audio8-TTS-Realistic-0.6b?blobs=true",
    headers={"User-Agent": "Mozilla/5.0"},
)
d = json.load(urllib.request.urlopen(req, timeout=30))
total = 0
for s in d.get("siblings", []):
    sz = s.get("size") or 0
    total += sz
    print("%12s  %s" % (format(sz, ","), s.get("rfilename")))
print("TOTAL %s bytes = %.0f MiB" % (format(total, ","), total / 1024 / 1024))
