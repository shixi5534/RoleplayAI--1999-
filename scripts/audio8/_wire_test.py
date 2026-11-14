"""联调脚本：上传参考音频 → 建档案 → 绑定角色 → 合成试听。"""
import json
import sys

import httpx

API = "http://127.0.0.1:8777"
REF = "frontend/assets/voice/wu_ming_zhe/en/08.mp3"
REF_TEXT = (
    "It was simple to convince him to put on the mask, "
    "but I wish I had done something, anything else."
)
CID = "wu_ming_zhe"

c = httpx.Client(base_url=API, timeout=300.0)

# 1 上传参考音频
with open(REF, "rb") as f:
    data = f.read()
r = c.post(
    "/voice/references",
    files={"audio": ("08.mp3", data, "audio/mpeg")},
    data={
        "name": "wu_ming_zhe-en-08",
        "language": "en",
        "consent_confirmed": "true",
        "consent_note": "自有游戏配音素材",
    },
)
print("upload", r.status_code, r.text[:400])
r.raise_for_status()
ref = r.json()
ref_id = ref["id"]

# 2 建档案
prof = {
    "name": "无名者 · 英配克隆",
    "engine": "audio8",
    "language": "en",
    "reference_id": ref_id,
    "reference_text": REF_TEXT,
    "params": {"speed": 1.0},
    "description": "用游戏原配音 en/08 做零样本克隆",
}
r = c.post("/voice/profiles", json=prof)
print("profile", r.status_code, r.text[:300])
r.raise_for_status()
pid = r.json()["id"]

# 3 绑定角色
r = c.put(f"/voice/characters/{CID}/binding", json={"profile_id": pid})
print("binding", r.status_code, r.text[:300])
r.raise_for_status()

# 4 合成
r = c.post("/voice/synthesize", json={"text": "You came back. I did not expect that.", "character_id": CID})
print("synth", r.status_code, len(r.content), dict(r.headers))
if r.status_code == 200:
    open("scripts/audio8/_out/bound.wav", "wb").write(r.content)
print("REF", ref_id, "PROFILE", pid)
