"""spoken 库是否覆盖了结构化资料的所有主题？没覆盖的那些，加进 scope 后会不会被挤掉。"""
import io
import json

st = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())
struct = [it for it in st if not (it.get('meta') or {}).get('source_type')]

# spoken 库从哪来
sp_path = 'data/knowledge/lore_wu_ming_zhe_spoken.json'
sp = json.loads(io.open(sp_path, encoding='utf-8').read())
print("spoken 条目 %d / 结构化 %d" % (len(sp), len(struct)))

# spoken 的 meta 看看结构
m = sp[0].get('meta') or {}
print("spoken meta keys:", list(m.keys()))
print("spoken meta 样例:", json.dumps(m, ensure_ascii=False)[:400])

# 结构化资料的 title 清单 vs spoken 是否覆盖
from collections import Counter
st_titles = Counter((it.get('meta') or {}).get('title') for it in struct)
print("\n结构化资料 title → spoken 里是否有对应文本:")
sp_all = "".join(x.get('text', '') for x in sp)
for t, n in st_titles.most_common():
    # 用 title 的核心词判断
    key = str(t).replace('_', ' ')
    hit = key in sp_all or str(t)[:6] in sp_all
    print("   %-32s %2d 条   spoken覆盖=%s" % (str(t)[:32], n, "✓" if hit else "✗"))

print("\nspoken 平均长度: %d 字 / 总 %d 字" % (
    sum(len(x.get('text', '')) for x in sp) // len(sp),
    sum(len(x.get('text', '')) for x in sp)))
print("结构化总 %d 字" % sum(len(it['text']) for it in struct))
