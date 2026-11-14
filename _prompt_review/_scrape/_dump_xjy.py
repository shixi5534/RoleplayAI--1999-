import json, io
d = json.load(open('_xiaojingyu.json', encoding='utf-8'))
print(type(d), list(d.keys()) if isinstance(d, dict) else len(d))
for k, v in (d.items() if isinstance(d, dict) else []):
    print('---', k, type(v).__name__, len(v) if isinstance(v, (str, list, dict)) else v)
# dump prompt text
for key in ('prompt', 'text', 'content', 'data'):
    if isinstance(d, dict) and isinstance(d.get(key), str):
        io.open('_xiaojingyu_prompt.txt', 'w', encoding='utf-8').write(d[key])
        print('WROTE', key, len(d[key]))
        break
