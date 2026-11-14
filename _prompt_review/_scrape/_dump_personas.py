import json, io

d = json.load(open('_personas.json', encoding='utf-8'))
items = d['items']
lines = []
for i, it in enumerate(items):
    desc = it['description'].replace('\n', ' ')
    lines.append('\t'.join([str(i), it['id'], it['category'], it['author'],
                            it['title'], desc[:100]]))
io.open('_personas_list.txt', 'w', encoding='utf-8').write('\n'.join(lines))
print('rows', len(lines))
