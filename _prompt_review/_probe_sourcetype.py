"""按 meta.source_type 切分语料质量——这是可执行的修复抓手。"""
import collections
import io
import json

d = json.loads(io.open('data/knowledge/lore_wu_ming_zhe.json', encoding='utf-8').read())
n = len(d)

kinds = collections.Counter()
for it in d:
    m = it.get('meta') or {}
    kinds[m.get('source_type') or '(结构化资料/无source_type)'] += 1
print("总 %d 条，按 source_type 分布：" % n)
for k, v in kinds.most_common():
    print("   %-40s %4d  %5.1f%%" % (k, v, 100.0 * v / n))

# 字符量
chars = collections.Counter()
for it in d:
    m = it.get('meta') or {}
    chars[m.get('source_type') or '(结构化资料)'] += len(it.get('text', ''))
print("\n按字符总量：")
for k, v in chars.most_common():
    print("   %-40s %7d 字  %5.1f%%" % (k, v, 100.0 * v / sum(chars.values())))

# 字幕类内部：是否含「来源：B站」与 whisper
sub = [it for it in d if (it.get('meta') or {}).get('source_type') == 'bilibili_transcript']
print("\n字幕类 %d 条中：" % len(sub))
print("   含 whisper 转写声明: %d" % sum(1 for it in sub if 'whisper' in it['text']))
print("   含 B站 URL: %d" % sum(1 for it in sub if 'B站' in it['text']))
print("   平均长度: %d 字" % (sum(len(it['text']) for it in sub) // max(1, len(sub))))

# 重复：同一视频同一分P 重复出现
titles = collections.Counter()
for it in sub:
    m = it.get('meta') or {}
    titles[(m.get('doc_id'), m.get('section'))] += 1
dup = {k: v for k, v in titles.items() if v > 1}
print("\n   同一(doc_id, section) 重复出现: %d 组，涉及 %d 条"
      % (len(dup), sum(dup.values())))
for k, v in list(dup.items())[:5]:
    print("     %s ... ×%d" % (str(k[0]), v))

# 结构化资料条数
struct = [it for it in d if not (it.get('meta') or {}).get('source_type')]
print("\n结构化资料 %d 条，平均 %d 字" % (
    len(struct), sum(len(it['text']) for it in struct) // max(1, len(struct))))
print("\n结构化资料的 title 分布（前 15）：")
tt = collections.Counter((it.get('meta') or {}).get('title') for it in struct)
for k, v in tt.most_common(15):
    print("   %-55s %d" % (str(k)[:55], v))
