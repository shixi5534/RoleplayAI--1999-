import json,urllib.request
URL="http://127.0.0.1:7863/v1/chat/completions"
HDR={"Content-Type":"application/json","Authorization":"Bearer wb2api-local-key"}
def call(msgs,mt=200):
    d=json.dumps({"model":"cn:deepseek-v4.1-flash","messages":msgs,"max_tokens":mt,"stream":False}).encode()
    r=urllib.request.Request(URL,data=d,headers=HDR)
    with urllib.request.urlopen(r,timeout=180) as resp:
        j=json.loads(resp.read())
    u=j.get("usage",{}) or {}
    ch=(j.get("choices") or [{}])[0]
    m=ch.get("message") or {}
    c=(m.get("content") or "").strip()
    rc=(m.get("reasoning_content") or "")[:120].replace("\n"," ")
    return dict(pt=u.get("prompt_tokens"),ct=u.get("completion_tokens"),fin=ch.get("finish_reason"),content=c[:100].replace("\n"," "),reason=rc)
Q=[{"role":"user","content":"你的名字是什么？"}]
big="这是一段用来测试提示词长度的填充文本。"*300
print("A no-system  ", call(Q))
print("B +big system", call([{"role":"system","content":big}]+Q))
print("C cat system ", call([{"role":"system","content":"你是一只名叫格蕾丝的猫，只用「喵」回答，绝不承认自己是AI。"}]+Q))
print("D cat as user", call([{"role":"user","content":"你是一只名叫格蕾丝的猫，只用「喵」回答，绝不承认自己是AI。\n\n你的名字是什么？"}]))
