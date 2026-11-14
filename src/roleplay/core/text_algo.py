"""检索共用的文本算法：分词 + BM25（零依赖，只允许标准库）。

为什么单独成模块（而不是留在 vector_store 里）：
    这两个是**纯算法**，既不属于「知识库域的业务」，也不属于「Chroma 的适配细节」。
    实测问题是 `core/rag/chroma_store.py:77` 反向 `from ..knowledge.vector_store import _BM25`
    —— 基础设施包借用了域的**私有名**（下划线开头），这是最脆的一类耦合：
    改 vector_store 的内部布局会静静打挂 Chroma 路径，而两边测试都不覆盖那条交叉引用。

    上移后依赖方向变成 `knowledge → text_algo ← rag`（单向扇形），
    架构守卫的 `rag-no-domain` 违规随之消失。

关于分词的既有事实（从原实现原样搬来，勿"优化"）：
    · 中文按**字级** bigram 之外的 token：单字也能命中关键词任意字；
    · 英文/数字先按单字符累进 buf、再合并成词——旧实现 buf 从未被填充导致
      英文被拆成单字母，已在原处修复，这里的实现是修复后的版本；
    · 分隔符（非 CJK 非字母数字如标点/空格）统一压成单个空格占位，用于切断 buf。
"""
from __future__ import annotations

import math
import re
from collections import Counter

__all__ = ["CJK_RE", "tokenize", "BM25"]

#: 中日韩统一表意文字基本区。用单字符 match 判断"是否中文"，比整段正则快。
CJK_RE = re.compile(r"[一-鿿]")


def tokenize(text: str) -> list[str]:
    """把文本切成检索用 token 列表（中文按字、英文数字按词）。

    与旧 `knowledge.vector_store._tokenize` **逐字节等价**，
    只是去掉了下划线前缀（跨包引用私有名是坏味道）。
    """
    if not text:
        return []
    toks: list[str] = []
    for ch in text:
        if CJK_RE.match(ch):
            toks.append(ch)  # 中文：字级 token，命中关键词任意字
        elif ch.isalnum():
            toks.append(ch.lower())  # 英文/数字：先单字符暂存，下面归并
        else:
            toks.append(" ")  # 分隔符
    # 把连续英文/数字字符合成词
    words: list[str] = []
    buf = ""
    for t in toks:
        if t == " ":
            if buf:
                words.append(buf)
                buf = ""
            continue
        if len(t) == 1 and t.isascii() and t.isalnum():
            buf += t
        else:
            if buf:
                words.append(buf)
                buf = ""
            words.append(t)
    if buf:
        words.append(buf)
    return [w for w in words if w.strip()]


class BM25:
    """紧凑 Okapi BM25（k1=1.5, b=0.75），语料规模小，内存索引足够。

    与旧 `knowledge.vector_store._BM25` 行为完全一致；参数刻意写死在类里而不做成
    构造参数：k1/b 的取值是当初对语料实测调出来的，暴露成参数只会让人随手改坏
    且没有评测守护。要调就改这里并附实测数据。
    """

    def __init__(self, corpus: list[str]) -> None:
        self._docs = [tokenize(d) for d in corpus]
        self._n = len(self._docs)
        self._doc_len = [len(d) for d in self._docs]
        self._avgdl = (sum(self._doc_len) / self._n) if self._n else 0.0
        self._idf: dict[str, float] = {}
        self._postings: dict[str, list[tuple[int, int]]] = {}
        df: dict[str, int] = {}
        for i, d in enumerate(self._docs):
            # Counter 一次线性扫描即可；旧写法 {tok: d.count(tok) for tok in set(d)}
            # 对每个词都要整篇扫一遍，是 O(L²)。实测 500 篇×600 字：1.27s → 0.053s（24×）。
            for t, f in Counter(d).items():
                df[t] = df.get(t, 0) + 1
                self._postings.setdefault(t, []).append((i, f))
        for t, c in df.items():
            # 平滑 idf，避免罕见词爆炸
            self._idf[t] = math.log(1 + (self._n - c + 0.5) / (c + 0.5))
        self._k1 = 1.5
        self._b = 0.75

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out = [0.0] * self._n
        for term in set(q):
            idf = self._idf.get(term)
            if idf is None:
                continue
            for i, f in self._postings.get(term, []):
                denom = (
                    f
                    + self._k1
                    * (
                        1
                        - self._b
                        + self._b * self._doc_len[i] / (self._avgdl or 1)
                    )
                )
                out[i] += idf * (f * (self._k1 + 1)) / denom
        return out
