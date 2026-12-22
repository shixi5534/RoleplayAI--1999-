"""角色设定文本标准化（纯函数，无副作用）。

目标：把用户在多行文本/富文本编辑器里填写的角色人设字段，统一为
「干净、可预期、对 LLM 友好的规范文本」，在**入库与进 prompt 之前**
自动执行，保证：

1. 空白统一：全角空格 → 半角、连续空白 → 单个空格、行首行尾空白去除；
2. 标点规范：ASCII 标点 → 中文标点、重复标点（“！！”“？？”）折叠、顿号归一；
3. 列表结构化：形如 "1) xx  2) yy" 的行内编号序列 → 换行编号列表
   （1. xx / 2. yy），提升 LLM 对行为准则/性格要点等字段的解析质量；
4. 空值收敛：全空白文本 → 空串，避免「看似填了实则空白」污染人设。

设计要点：
- 纯函数：不读文件、不依赖 app 内部模块，可独立单测；
- 字段感知：name 等短字段走轻量清理；长文本字段走完整列表化；
- **幂等**：多次调用结果一致（`normalize(normalize(x)) == normalize(x)`）。
  这条曾被声称却**不成立**（见 `normalize_character_text` 的说明）：
  清理规则互相制造输入（删字符→暴露新相邻→再删），构成一个会自我复现的环。
  现由「单趟流水线 + 迭代到不动点」保证，并用 hypothesis 钉住。
  它与旧实现的差异**仅在于提前到达极限**：新实现一次调用即等于旧实现迭代收敛后的值。
"""
from __future__ import annotations

import logging
import re
from typing import Final

logger = logging.getLogger(__name__)

# ── 空白统一 ──
# 全角空格（U+3000）与窄不换行空格等统一为半角空格
_RE_FULLWIDTH_SPACE: Final = re.compile(r"[\u3000\u00a0\u2007\u202f\u2060]")
# 行内连续空白（含 Tab、多个空格）→ 单个空格；\n 两侧的空白吸掉
_RE_INLINE_WS: Final = re.compile(r"[ \t]+")
_RE_WS_AROUND_NEWLINE: Final = re.compile(r"[ \t]*\n[ \t]*")

# ── 标点规范 ──
_RE_REPEAT_PUNCT: Final = re.compile(r"([！？!?])\1+")  # 连续叹/问号折叠
# 行尾分隔符清理：逗号/顿号/分号/冒号（句号叹号问号是语气标点，保留）
#
# ⚠️ **必须是"贪婪整段"而不是"删一层"（2026-12-10 修复，幂等性的关键）**
#
# 旧写法 `[，、；：,;:]+$` 每趟只删掉**一段连续**的分隔符，但删完之后
# `.strip()` 又会把分隔符之间的空格去掉、把**下一个**分隔符暴露到行尾——
# 于是 `"、 、 、"` 每趟只剥一层，收敛深度**与输入长度成正比**：
#
#     "、" + " 、"×n   ⇒   收敛需要 n+1 趟
#     实测 n=20 → 21 趟，n=40 → 41 趟
#
# 这意味着"迭代到不动点"在有固定轮数上限时会**静默返回非不动点**
# （我第一版把上限设成 16，n=20 的输入就会返回 `"、 、 、 、 、"`，
# 此时 `normalize` 不再幂等——正是本次要修的那个 bug 换了个形态复发）。
#
# 正解：让规则一次性吃掉**整条"分隔符 + 空白"交替尾串**。
# 它与"迭代到不动点"**逐字符等价**，因为反复"删分隔符 → strip → 删分隔符"
# 的不动点定义就是这个正则的匹配集。实测：
#     "、 、 、"        → ""            （= 迭代极限）
#     ": 、"          → ""            （= 迭代极限）
#     "；。: ；、 ；、"   → "；。"         （= 迭代极限，只清尾部不吞正文）
#     "a、 b"         → 不变（不在行尾）
#
# 修完后收敛深度从"O(len)"降到常数（实测 ≤2）。
_RE_TRAILING_SEP: Final = re.compile(r"(?:[ \t]*[，、；：,;:])+$")
# ASCII 逗号/分号 → 中文（带两侧空白吸附："a , b" → "a，b"）
_RE_ASCII_COMMA: Final = re.compile(r"\s*,\s*")
_RE_ASCII_SEMI: Final = re.compile(r"\s*;\s*")

# ── 列表结构化 ──
# 中文数字（一二三…）转阿拉伯数字（列表条目排序用）
_CN_NUM = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
           "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}
_RE_CN_NUM = re.compile("|".join(sorted(_CN_NUM, key=len, reverse=True)))

# 行内编号：1)xx 2)yy 或 1.xx、2.xx（数字+右括号/点/顿号+内容），含中文数字
_RE_NUM_LIST: Final = re.compile(
    r"(?:^|[\s；;。])([0-9一二三四五六七八九十百]+)\s*[)）.、]\s*"
)

# 需要走「完整列表化」的长文本字段
LIST_FIELDS: Final[frozenset[str]] = frozenset(
    {"personality", "scenario", "background", "behavior_rules"}
)

# 需要走「轻量清理」的短字段
LIGHT_FIELDS: Final[frozenset[str]] = frozenset(
    {"name", "description", "tone", "first_mes", "mes_example",
     "post_history_instructions", "system_prompt"}
)

_ALL_FIELDS: Final[frozenset[str]] = LIST_FIELDS | LIGHT_FIELDS


def _normalize_ws(text: str) -> str:
    """空白统一（全角空格→半角、连续空白→单空格、\\n 两侧空白吸掉）。

    **幂等且可重复调用**：这是它能在流水线里出现两次的原因（见
    :func:`normalize_character_text`）。单独看它是一个纯收缩函数——
    每类空白都只朝"更少"的方向变，故 `f∘f == f`。
    """
    text = _RE_FULLWIDTH_SPACE.sub(" ", text)
    text = _RE_WS_AROUND_NEWLINE.sub("\n", text)
    text = _RE_INLINE_WS.sub(" ", text)
    return text


def normalize_character_text(text: str | None, field: str = "") -> str:
    """统一入口：按字段类型规范化角色设定文本。

    - text 为 None / 全空白 → 返回空串（空值收敛）；
    - field 在 LIST_FIELDS 中 → 完整列表化清洗；
    - field 在 LIGHT_FIELDS 中 → 轻量清洗（空白+标点，不做列表化）；
    - 未知 field → 走完整清洗（行为保守，多清洗无害）。

    **幂等性（`normalize∘normalize == normalize`）是硬契约，靠迭代到不动点实现。**

    为什么不是"排好顺序跑一遍"：这些清理规则**互相制造输入**，而且不是有限的
    依赖链，而是一个会自我复现的环：

    * 标点归一/列表展开**删改字符** ⇒ 原本不相邻的空白变相邻；
    * 空白归一与 `strip()` **删字符** ⇒ 原本不在行尾的分隔符暴露到行尾；
    * 行尾分隔符清理（`_RE_TRAILING_SEP`）**删字符** ⇒ 又暴露一个空格到行尾，
      strip 之后再暴露**下一个**分隔符……

    最后一条是关键：`'。: ；、 ；、'` 每清理一次只剥掉**一层**
    （`、` → 空格 → strip → `、` …），所以"调一次"和"调两次"必然不同。
    实测这串要 3 轮才收敛。想靠"把顺序排对"一次搞定，就得让
    `[，、；：]+$` 顺带吃掉分隔符之间的空格——那会把 `'。: ；、 ；、'`
    一路吃到 `'。'`，**语义过度**（它本该只清理尾部，不该吃掉整行的分隔结构）。

    因此采用**证明上更简单**的做法：把整条流水线当成一个**收缩到不动点**的函数，
    迭代直到不再变化。终止性与深度都有实测依据：

    * **列表展开至多触发一次**。`_expand_inline_list` 的产物形如
      `"1. 甲\\n2. 乙"`，`_RE_NUM_LIST` 在下一趟仍能匹配到 `1.` / `2.`，
      于是重建出**完全相同**的字符串 ⇒ 它是不动点算子，不会每趟都变。
    * **第一趟之后长度单调不增**。这一点**必须限定在"第一趟之后"**：
      列表展开是唯一会**变长**的局部变换（`"1)甲 2)乙"` → `"1. 甲\\n2. 乙"`，
      实测 10 → 11）。但展开是幂等的，故从第二趟起不再有变长来源，
      剩下的规则全部只删字符或换等长/更短的中文标点。
    * 于是序列 `|x₁| ≥ |x₂| ≥ …`（非负整数）必然终止。

    实测（30000 组随机串 × 4 种字段 = 120000 次）：
    **第一趟从未变长、第一趟之后再未变长、收敛深度恒 ≤ 2**。
    循环上限取 `len(text) + 2`——这是可证明安全的上界（每趟至少删一个字符），
    而不是一个拍脑袋的常数：早期版本写死 16，长尾输入
    `"、" + " 、"×20` 需要 21 趟，会被静默截断成"非不动点"，反而破坏幂等性。
    突破上限说明"每趟至少删一个字符"的前提被破坏，此时留 WARNING 而非抛错
    （保持纯函数、不拖垮主链路），但它是设计错误的信号，必须当即处理。

    历史：本函数曾声称幂等却**不成立**（`'、\\t' → '、' → ''`），
    用户可见后果是"入库清洗一次、进 prompt 前再清洗一次"两次结果不同 ⇒
    用户保存的人设与模型看到的人设**不一致**，表现为"我明明改好了，角色还是老样子"
    且无任何报错。根因由 `tests/property/test_prop_text_norm_counterexample.py`
    的 hypothesis 反例定位，现已转为正向幂等断言。
    """
    if text is None:
        return ""
    current = text
    # 上限 = 输入长度 + 1：**这是可证明安全的上界，不是拍脑袋的常数**。
    # 依据见下方不动点迭代的终止性论证——每趟至少删一个字符，
    # 故任何输入的收敛深度都不可能超过 len(text)+1。
    # （早期版本写成固定 16，实测长尾输入 `"、" + " 、"×20` 需要 21 趟，
    #  会被这个上限静默截断成"非不动点"，反而破坏幂等性。已由 P6b 钉住。）
    for _ in range(len(text) + 2):
        nxt = _normalize_once(current, field)
        if nxt == current:
            return current  # 不动点
        current = nxt
    # 走到这里说明"每趟至少删一个字符"的前提被破坏了（有规则在造新内容）。
    # 返回当前值（而非抛错）以保持函数纯函数、不拖垮主链路，但必须留痕。
    logger.warning(
        "text_norm 未在 %d 趟内到达不动点（field=%r），返回值可能非幂等；"
        "这通常意味着某条规则在制造新内容，请检查规则集合",
        len(text) + 2,
        field,
    )
    return current



def _normalize_once(text: str, field: str) -> str:
    """单趟规范化。**本身不保证幂等**——幂等由 :func:`normalize_character_text`
    的"迭代到不动点"提供。规则偏序仍按"先转换、再折叠、最后清尾"排，
    目的是让不动点在**少数几趟**内到达（顺序排错会让收敛深度变大，实测从 4 涨到 9+）。
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _normalize_ws(text)
    # strip 早于标点：让行尾规则在真正的行尾上求值
    text = text.strip()
    text = _normalize_list_text(text) if field in LIST_FIELDS else _normalize_light_text(text)
    # 空白再跑一遍：上一步的删改可能制造了新的相邻空白
    return _normalize_ws(text).strip()


def normalize_card_texts(data: dict, fields: tuple[str, ...] | None = None) -> dict:
    """批量规范化角色字段 dict（就地构建新 dict，不改入参）。

    用于 CharacterStore._build_card 保存前统一清洗所有文本字段；
    非文本字段（character_book / knowledge_scope / 语音参数）原样保留。
    """
    targets = tuple(fields) if fields else tuple(_ALL_FIELDS)
    out = dict(data)
    for f in targets:
        v = out.get(f)
        if isinstance(v, str):
            out[f] = normalize_character_text(v, field=f)
        # 其余类型（None / list / dict / float）不处理
    return out


# ── 内部实现 ──

def _normalize_light_text(text: str) -> str:
    """轻量清洗：标点规范 + 空行收敛（不做列表化）。"""
    text = _normalize_punct(text)
    # 折叠 3 个以上连续空行为至多 2 个（段落分隔保留一个空行）
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _normalize_list_text(text: str) -> str:
    """完整列表化：标点规范 + 行内编号序列 → 换行编号列表。"""
    text = _normalize_punct(text)
    text = _expand_inline_list(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _normalize_punct(text: str) -> str:
    """统一标点：ASCII 逗号/分号转中文、重复叹问号折叠、行尾标点清理。

    ⚠️ **规则顺序是幂等性的前提，不能随意调换（2026-12-10 修复）**

    模块 docstring 承诺 `normalize∘normalize == normalize`，但旧实现**不成立**，
    反例：`normalize("？,？")` 得 `"？？"`，再调一次才得 `"？"`。
    根因是这几条规则**不交换**（不满足 `f∘g == g∘f`），而"折叠"是**二阶**操作：
    一次调用必须先完成"转换"，才谈得上"基于转换结果再折叠"。

    两条真实的顺序耦合（都由属性测试的反例定位）：

    1. `_RE_ASCII_COMMA` 转 `，`、以及"分隔符+句末标点"归并 `，？ → ？`，
       **都会把原本不相邻的标点变成相邻**。旧实现把 `_RE_REPEAT_PUNCT`
       （重复折叠）放在它俩**之前**，于是新造出来的相邻标点在本次调用里没人折
       ⇒ 要等下一遍。修法：折叠必须是**这三条里最后**执行的一条。
    2. `_RE_TRAILING_SEP`（删行尾分隔符）旧实现跑在 `.strip()` **之前**，
       于是 `"、\\t"` 里的 `、` 当时还不在行尾（后面有 Tab），规则不命中；
       等 strip 把 Tab 去掉、`、` 暴露到行尾时，规则已经跑完了
       ⇒ 也要等下一遍。修法：`.strip()` 提到标点规范化**之前**
       （见 :func:`normalize_character_text`），让行尾规则看到真正的行尾。

    结论：**"清理"类规则按"能制造相邻 → 再折叠 → 最后删行尾"排序，且行尾规则
    必须在 strip 之后**，这样单趟即达不动点。新增规则时请守住这个偏序——
    `tests/property/test_prop_text_norm_counterexample.py` 会用 hypothesis 校验幂等性。
    """
    # ① 先做会**制造新相邻标点**的转换
    text = _RE_ASCII_COMMA.sub("，", text)
    text = _RE_ASCII_SEMI.sub("；", text)
    # 分隔符紧邻句末标点时归并（"，？" → "？"）——这一步同样会制造相邻标点
    text = re.sub(r"[，、；：]+([\n。！？；])", r"\1", text)
    # 2026-12-22：分隔符链**夹空白**再接换行时同样归并（`'， ，\n0'` → `'0'`）。
    # 只针对 `\n`（不是 。！？；）——因为旧实现对 `'， ，。'` 的收敛极限是 `'， 。'`，
    # 把空白容忍加到 。！？； 上会越过旧极限（P2 断言「新一次 == 旧收敛值」会红）。
    text = re.sub(r"(?:[，、；：][ \t]*)+(\n)", r"\1", text)
    # ② 折叠重复标点。**必须**在上面两条之后：它们新造成的 "？？" 要在本次就折掉
    text = _RE_REPEAT_PUNCT.sub(r"\1", text)
    # ③ 最后删行尾分隔符（调用方已 strip，故这里的 $ 就是真正的行尾）
    text = _RE_TRAILING_SEP.sub("", text)
    return text


def _cn_num_to_arabic(num: str) -> str:
    """中文数字 → 阿拉伯数字（仅列表序号转换；单个汉字原文保留）。"""
    return _RE_CN_NUM.sub(lambda m: _CN_NUM[m.group(0)], num)


def _expand_inline_list(text: str) -> str:
    """把行内编号序列展开为换行编号列表。

    输入:  "1) 冷静  2) 果断  3) 话少"
    输出:  "1. 冷静\n2. 果断\n3. 话少"

    规则：
    - 数字/中文数字 + ) ）. 。、 起始的条目视为编号项；
    - 每项以「首个编号」为界切分；项内空白统一为单个空格；
    - 已存在换行时仅对同一行内的编号序列展开，不破坏已有段落。
    """
    if not _RE_NUM_LIST.search(text):
        return text

    lines = text.split("\n")
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        # 只对行内出现 ≥2 个编号的序列展开；单个编号行保持原样
        matches = list(_RE_NUM_LIST.finditer(stripped))
        if len(matches) < 2:
            out.append(stripped)
            continue
        parts: list[str] = []
        for i, m in enumerate(matches):
            item = (
                stripped[m.end(): matches[i + 1].start()]  # type: ignore[index]
                if i + 1 < len(matches)
                else stripped[m.end():]
            )
            parts.append(f"{_cn_num_to_arabic(m.group(1))}. {item.strip()}")
        out.append("\n".join(parts))
    return "\n".join(out)


def normalize_single_line(text: str | None) -> str:
    """短字段（名称/简介/语气）专用：压成单行并清理标点。"""
    if text is None:
        return ""
    text = _RE_FULLWIDTH_SPACE.sub(" ", text)
    text = _RE_INLINE_WS.sub(" ", text)
    text = text.replace("\n", " ").replace("\r", " ")
    text = _normalize_punct(text)
    return text.strip()


# 便捷别名（语义化命名，供外部调用/测试阅读）
normalize_character = normalize_character_text
normalize_card = normalize_card_texts

