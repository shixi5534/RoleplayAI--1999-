import json, ssl, urllib.request, io, os

ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

def get(u):
    req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
    return urllib.request.urlopen(req, context=ctx, timeout=40).read()

d = json.load(open('_personas.json', encoding='utf-8'))
items = d['items']
# candidates: index in list + id
picks = [250, 0, 9, 10, 32, 69, 136, 39, 46, 179, 185, 6]
os.makedirs('_pp_prompts', exist_ok=True)
meta = []
for i in picks:
    it = items[i]
    pid = it['id']
    try:
        raw = get('https://kondius.cn/api/community/personas/%s/prompt' % pid)
        obj = json.loads(raw)
        p = obj.get('prompt') or ''
        fn = '_pp_prompts/%02d_%s.txt' % (i, pid)
        io.open(fn, 'w', encoding='utf-8').write(p)
        meta.append((i, pid, it['title'], it['author'], it['category'], len(p)))
    except Exception as e:
        meta.append((i, pid, it['title'], it['author'], 'ERR', str(e)))
io.open('_pp_prompts/_index.txt', 'w', encoding='utf-8').write(
    '\n'.join('\t'.join(map(str, m)) for m in meta))
print('done', len(meta))
