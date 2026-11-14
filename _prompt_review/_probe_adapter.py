import sys
sys.path.insert(0, "src")
from roleplay.core.knowledge.compendium_adapter import CompendiumRegistry, role_names_from_card

reg = CompendiumRegistry("./data/compendium_rag")
sc = reg.get()
print("searcher:", sc is not None)
names = {"无名者", "“无名者”", "无名者&槲寄生", "凯拉", "塞西莉", "无名者小姐", "格蕾丝", "淑女格蕾丝"}
QS = ["77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人",
      "飞蛾这个代号怎么来的", "在吗", "今天我什么都做不好", "推荐个电影呗", "苹果手机怎么充电"]
for q in QS:
    gs = sc.gate_seeds(q)
    ch = sc.retrieve(q, names)
    gr = [c.metadata["grade"] for c in ch]
    print(f"{q:22s} seeds={[s.name for s in gs]} n={len(ch)} grade={gr} score={[c.score for c in ch]}")
