import json,urllib.request
URL="http://127.0.0.1:7863/v1/chat/completions"
HDR={"Content-Type":"application/json","Authorization":"Bearer wb2api-local-key"}
def call(msgs):
    d=json.dumps({"model":"cn:deepseek-v4.1-flash","messages":msgs,"max_tokens":40,"stream":False}).encode()
    r=urllib.request.Request(URL,data=d,headers=HDR)
    with urllib.request.urlopen(r,timeout=120) as resp:
        j=json.loads(resp.read())
    u=j.get("usage",{}) or {}
    ch=(j.get("choices") or [{}])[0]
    msg=(ch.get("message") or {}).get("content") or ""
    return j.get("model"), u.get("prompt_tokens"), u.get("completion_tokens"), ch.get("finish_reason"), msg[:80].replace("\n"," ")
DEGRADED="You are a helpful assistant. Respond in the user's language, follow the user's instructions, and be direct and concise."
long_sys="请记住暗号：蓝鲸七号。" * 100
print("no-system      ", call([{"role":"user","content":"你的暗号是什么？"}][0:1]))
print("long-system    ", call([{"role":"system","content":long_sys},{"role":"user","content":"你的暗号是什么？"}]))
print("degraded-as-sys", call([{"role":"system","content":DEGRADED},{"role":"user","content":"你的暗号是什么？"}]))
print("short-sys-cat  ", call([{"role":"system","content":"你是一只猫，只用「喵」回答。"},{"role":"user","content":"你是谁？"}]))
