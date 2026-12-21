"""Compendium 简体中文剧情 → 结构化语料。

数据形态分两代，解析器**同时支持**（2026-12-14 上游重构后必须兼容两代）：

**旧版**（``readable/story_zh_CN_chapter_edition``，151 篇，已从上游移除）：

    # 篇名
    ## 目录                      ← 目录区，丢弃
    ## Part 1 · 摇滚电台          ← H2 = Part
    ### 序章0-1 `script 100001`  ← H3 = 剧情单元（scene）
    **维尔汀**：台词              ← 对话（**全角冒号在 ``**`` 之外**）
    是雨声。                      ← 旁白
    > 【标题卡】1966英国伦敦        ← 引用/标题卡
    音效-掌声（热情的）             ← 制作备注（非正典，丢弃）

**新版**（``readable/story_reader_linked/zh-CN``，148 篇，国服 4.1 基线）：

    # 11101 · 雷米特杯失窃案      ← H1 = 章（编号 · 标题）
    - 剧情单元：`16`              ← 头部元信息
    - 小径：`14`
    无数细小巧合碰撞出的街头喜剧    ← 章宣传语（非正文，丢弃）
    ## 目录                       ← 目录区，丢弃
    <a id="episode-1110101"></a>
    ## 1110101 · 领衔的人们        ← **H2 = 剧情单元（scene）**
    > 再见，母亲。将您那些怨怼…     ← 单元副标题（引用）
    <!-- reader-body:start -->     ← **正文区起点**
    彼得堡卧室内                   ← 旁白（地点行）
    **报童:** 大新闻！              ← 对话（**半角冒号在 ``**`` 之内**）
    > **标题卡：** TO BE CONTINUED ← 标题卡
    > **选项 1：** 没错，那就是我们  ← 选项（分支台词）
    ### 段落 1 · `script 101401`   ← **H3 = 段落（连载剧情的分节）**
    ### 小径 · 改装飞行             ← **H3 = 小径（夹在单元内的小场景）**
    <!-- reader-body:end -->
    <details><summary>客户端原文</summary>
    <!-- client-body:start --> … <!-- client-body:end -->  ← **旧版原文，重复收录，丢弃**
    </details>

三处**必须**按新版处理的差异（否则解析结果会错得很安静）：

1. **H2/H3 的语义对调**：新版 H2 才是剧情单元，H3 退化为单元内部的段落/小径。
   若沿用旧版「H2=Part、H3=scene」，148 篇里 1636 个单元会被压成 147 个 Part、
   单元变成 scene，图谱的场景边界与 ``script_id`` 归属全部错位。
2. **冒号位置**：旧版 ``**维尔汀**：台词``，新版 ``**报童:** 台词``（冒号在 ``**`` 内）。
   只认旧式会让新版 110,584 行对话**全部退化成旁白**，说话人归属彻底丢失。
3. **``client-body`` 是 ``reader-body`` 的旧版重复收录**（实测 473 对成对单元，
   字符集覆盖率中位 97.4%）。两者都收会把同一段剧情入库两遍，
   抽取配额翻倍且图谱边权重被重复计数。

本模块只做**确定性解析**：不调用任何模型，不改写一个字台词。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

# ── 行级正则 ──
RE_H1 = re.compile(r"^#\s+(?P<t>.+?)\s*$")
RE_H2 = re.compile(r"^##\s+(?P<t>.+?)\s*$")
RE_H3 = re.compile(r"^###\s+(?P<t>.+?)\s*$")
# 对话两种形态（2026-12-14 起两代语料并存）：
#   旧版 `**维尔汀**：台词`   —— 冒号在 ** 之外
#   新版 `**报童:** 大新闻！` —— 冒号在 ** 之内
# 用两个分支而不是「`\*\*...\*\*` 可选冒号」的单条正则，是为了让 `sp` 永远
# 不带冒号（`**报童:**` 若被贪婪匹配会得到 `报童:`，说话人名里残留冒号）。
RE_DIALOGUE_OUT = re.compile(
    r"^(?:[-*+]\s+)?\*\*(?P<sp>.+?)\*\*\s*[：:]\s*(?P<tx>.*)$")
RE_DIALOGUE_IN = re.compile(
    r"^(?:[-*+]\s+)?\*\*(?P<sp>.+?)\s*[：:]\*\*\s*(?P<tx>.*)$")
RE_ANCHOR = re.compile(r"^\s*<a\s+id=[^>]*>\s*</a>\s*$", re.I)
RE_NAV_MARK = re.compile(r"reading-navigation:(start|end)")
RE_TOC_HEAD = re.compile(r"^##\s*目录\s*$")
RE_HR = re.compile(r"^-{3,}\s*$")
RE_QUOTE = re.compile(r"^\s*>\s?(?P<t>.*)$")
RE_TITLE_CARD = re.compile(r"^\s*[【\[]\s*标题卡\s*[】\]]\s*(?P<t>.*)$")
RE_SCRIPT_SUFFIX = re.compile(r"\s*`script\s*(?P<sid>\d+)`\s*$")
RE_COMMENT = re.compile(r"<!--.*?-->", re.S)

# ── 新版（story_reader_linked）专用标记 ──
# 正文区：只有这两个标记之间的行才是正典剧情。区外的裸行是章宣传语
# （如「无数细小巧合碰撞出的街头喜剧」）或小径的道具说明，不是台词。
RE_BODY_START = re.compile(r"^<!--\s*reader-body:start\s*-->$")
RE_BODY_END = re.compile(r"^<!--\s*reader-body:end\s*-->$")
# 折叠区（<details>…</details>）：内含 client-body，是 reader-body 的旧版重复收录。
# 整段必须丢弃——实测 473 对成对单元字符覆盖率中位 97.4%，收了就是重复入库。
RE_DETAILS_OPEN = re.compile(r"^\s*<details\b", re.I)
RE_DETAILS_CLOSE = re.compile(r"^\s*</details>\s*$", re.I)
RE_SUMMARY = re.compile(r"^\s*</?summary\b", re.I)
# H2/H3 的编号前缀：`11401 · 空中戏法` / `段落 1 · `script 101401`` / `小径 · 改装飞行`
RE_EPISODE_NO = re.compile(r"^(?P<no>\d{3,})\s*·\s*")
RE_PARA_NO = re.compile(r"^段落\s*(?P<n>\d+)\s*·")
RE_TRAIL_HEAD = re.compile(r"^小径\s*·")
# 小径的元信息行：`- 元素：`1140101`` / `- 说明：…` / `- 操作：…`
RE_TRAIL_META = re.compile(r"^-\s*(?:元素|说明|操作|分类|章节 ID|剧情单元|小径)\s*[：:]\s*")
# 选项行：`> **选项 1：** 没错，那就是我们` / `- **选项：** …`
RE_OPTION = re.compile(r"^\s*[-*>]\s*\*\*选项\s*\d*\s*[：:]\s*\*\*\s*(?P<t>.*)$")
# 副标题行：`> **副标题：** 只是一块来自过去的碎片。`
RE_SUBTITLE = re.compile(r"^\s*>\s*\*\*副标题\s*[：:]\s*\*\*\s*(?P<t>.*)$")
# 标题卡：新版为 `> **标题卡：** 星`（冒号在 ** 内），旧版为 `> 【标题卡】星`
RE_TITLE_CARD2 = re.compile(r"^\s*>\s*\*\*标题卡\s*[：:]\s*\*\*\s*(?P<t>.*)$")
# 说话人名里的转义下划线与批次后缀：`警察\_1` → `警察`
RE_SPEAKER_JUNK = re.compile(r"\\_|[_＿]\d+$")
# Markdown 分隔线 `***` / `* * *`（新版正文里 2,443 行）：不是台词
RE_STARS = re.compile(r"^\*{3,}$|^(?:\*\s*){3,}$")

# ── 制作/美术备注（非剧情内容）──
# 这些行混在正文里，若不剔除会污染抽取与检索。但**判据必须是"形态"而非"含关键词"**：
# 实测存在大量以这些词开头的**真旁白**，例如
#   「镜头聚焦到字上，字逐渐淡去，画面只剩下淡黄色的纸张纹路。」（运镜描述）
#   「梁月从披风下掏出…将上面的界面展示给波蒂埃。」（关键词在句中）
#   「乔治橡树生长于七百年前…迎送了每一年学校的巡礼演出。」（演出在句尾）
# 因此下面每条规则都要求关键词处在**行首**且紧跟**序号/括号/分隔符/终止词**等
# 备注特有的形态；正文里的这些词一律不匹配（对应测试 test_production_notes_dropped
# 与 test_narration_with_keyword_kept）。
_NOTE_KW = (r"氛围图差分|氛围图|场景图|剧情场景|场景|特效|音效|镜头|差分|演出|"
            r"浮窗道具|浮窗|视频|美术|UI|界面|动画")
# A：`场景-黑屏` / `氛围图3：…` / `氛围图4（复用）：…` / `动画-6的…` / `音效、特效-…`
#    允许「关键词 + 任意个限定（序号/括号/加载切换）+ 可选并列符」重复出现，
#    再以分隔符引出内容——这样才能覆盖 `氛围图4（复用）：`（序号与括号并存）
#    和 `音效、特效-…`（两个关键词并列）这两种实测形态。
RE_PROD_NOTE = re.compile(
    rf"^\s*(?:(?:{_NOTE_KW})\s*(?:[0-9０-９]+|（[^）]{{0,10}}）|加载|切换|过渡)*"
    rf"\s*[、/／]?\s*)+[-－—：:]\s*.+$")
# B：整行就是一个关键词（`浮窗` / `特效` / `氛围图`）
RE_NOTE_BARE = re.compile(rf"^\s*(?:{_NOTE_KW})\s*$")
# C：关键词 + 终止词（`特效关闭` / `氛围图结束` / `视频开始`）
RE_NOTE_END = re.compile(
    rf"^\s*(?:{_NOTE_KW})\s*(?:结束|关闭|收起|开始|开启|恢复)\s*$")
# D：关键词打头的口语化备注（`浮窗，大一点…-世界地图…` / `黑屏，有海潮拍案的音效…`）
RE_NOTE_COMMA = re.compile(rf"^\s*(?:{_NOTE_KW}|黑屏)\s*[，,]\s*\S")
# E：`翻页特效-滤镜关闭` / `剧场场景-拉普拉斯科算中心-走廊`（关键词前还有 2~6 字定语）
RE_NOTE_VARIANT = re.compile(
    r"^\s*.{1,6}(?:音效|特效|氛围图|场景|镜头)\s*[-－—/／]\s*.+$")
# F：短行以 音效/特效 收尾（`接过小皮箱音效`）
RE_NOTE_TAIL = re.compile(r"^\s*.{2,20}(?:音效|特效)\s*$")
RE_PROD_NOTE2 = re.compile(r"^\s*[\u4e00-\u9fff·]{2,20}神秘术特效\s*$")
# G：纯演出转场标记，允许用顿号/逗号串起来（`特效关闭，氛围图结束`）
_CUE_TOK = (r"渐黑|渐白|渐入|长黑|黑屏|黑幕|淡入|淡出|切至|转场|地标|"
            r"消人|消回忆|浮窗道具收起|消浮窗|收起浮窗道具|替换浮窗|"
            r"特效关闭|特效开启|氛围图结束|氛围图开始|视频开始|视频结束|完")
RE_CUE = re.compile(rf"^\s*(?:{_CUE_TOK})(?:\s*[，,、]\s*(?:{_CUE_TOK}))*\s*$")


def is_production_note(s: str, *, in_dialogue: bool = False) -> bool:
    """该行是否为制作/美术备注（非正典台词）。

    ``in_dialogue=True``（该行是 ``**说话人**：内容`` 的**内容**部分）时，
    额外排除 ``RE_NOTE_COMMA``：实测存在**真台词本身以关键词+逗号开头**的情况——

        **马科尔**：镜头，看过来，这正是本次事件中的人类代表——

    这是台词而非备注，误删会丢掉一句真实对白（测试
    ``test_dialogue_starting_with_keyword_kept`` 锁住该行为）。
    而 ``**助理希曼**：场景-拉普拉斯科算中心-走廊`` 这类"台词内容整体就是备注"
    仍由规则 A 正确剔除。

    另：以 ``镜头`` 打头、后接白话长句的**运镜描述**（如「镜头向下滑，露出…」）
    **刻意不判为备注**——与真旁白形态不可区分，全语料仅约 5 行（<0.005%），
    误删代价远高于保留。参见 ``test_camera_direction_intentionally_kept``。
    """
    if (RE_PROD_NOTE.match(s) or RE_NOTE_BARE.match(s)
            or RE_NOTE_END.match(s) or RE_NOTE_VARIANT.match(s)
            or RE_NOTE_TAIL.match(s) or RE_PROD_NOTE2.match(s)
            or RE_CUE.match(s)):
        return True
    if not in_dialogue and RE_NOTE_COMMA.match(s):
        return True
    return False

# 泛称说话人：不构成可图谱化实体。
# 注意 `？？？` 是全角问号（U+FF1F），不是 ASCII `?`——早期只写 `\?` 导致
# 全语料出现 1,506 次的 `？？？` 未被识别（测试捕获）。
GENERIC_SPEAKER = re.compile(
    r"^(?:[?？]{2,}|未知|旁白|众人|人们|市民(?:观众)?[ⅠⅡⅢⅣ\d]*|路人[甲乙丙丁]?|"
    r"士兵[甲乙丙丁]?|守卫[甲乙丙丁]?|观众[甲乙丙丁]?|人群|所有人|大家|"
    r"广播|无线电|通讯|系统|画外音|声音|旁白者|门卫|服务员|女仆|侍者|"
    r"研究员[甲乙丙]?|工作人员[甲乙丙]?|学生[甲乙丙]?)$")


def is_generic_speaker(name: str) -> bool:
    """泛称/占位说话人：对话归属不可靠，抽取时降权但不丢弃。"""
    n = (name or "").strip()
    if not n:
        return True
    return bool(GENERIC_SPEAKER.match(n))


def clean_speaker(name: str) -> str:
    """规范化说话人名。

    新版语料实测两类脏数据（全语料仅 37 行，但会污染实体图谱）：

    - ``警察\\_1`` / ``？？？\\_2``：批量登场角色用「反斜杠+下划线+序号」区分，
      反斜杠是 Markdown 转义残留，序号是同一角色的第 N 次出场——
      去掉后才是可链接的角色名（``警察``）。
    - 名字里残留的 ``*`` / 反引号（加粗嵌套或代码标记未剥离）。

    空名返回 ``""``（调用方据此降级为旁白）。
    """
    n = (name or "").strip()
    if not n:
        return ""
    n = n.replace("\\", "")
    n = RE_SPEAKER_JUNK.sub("", n)
    n = n.replace("*", "").replace("`", "").strip()
    return n


@dataclass
class Turn:
    """一行剧情内容。"""

    kind: str          # dialogue | narration | quote | title_card
    speaker: str       # dialogue 专用，其余为 ""
    text: str

    @property
    def is_dialogue(self) -> bool:
        return self.kind == "dialogue"


@dataclass
class Scene:
    """剧情单元（H3）。"""

    title: str
    script_id: str
    turns: list[Turn] = field(default_factory=list)


@dataclass
class Part:
    """Part（H2）。"""

    title: str
    scenes: list[Scene] = field(default_factory=list)


@dataclass
class Chapter:
    """一篇剧情（一个 .md 文件）。"""

    doc_id: str
    title: str
    category: str
    source_file: str
    chapter_id: str = ""
    units: str = ""
    parts: list[Part] = field(default_factory=list)

    @property
    def turns(self) -> list[Turn]:
        return [t for p in self.parts for s in p.scenes for t in s.turns]

    def n_turns(self) -> int:
        return sum(len(s.turns) for p in self.parts for s in p.scenes)


_RE_MD_BOLD = re.compile(r"\*\*(?P<x>.+?)\*\*")
_RE_MD_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(?P<x>.+?)(?<!\*)\*(?!\*)")
_RE_MD_CODE = re.compile(r"`(?P<x>[^`]*)`")
_RE_MD_LINK = re.compile(r"\[(?P<x>[^\]]*)\]\([^)]*\)")
_RE_MD_BR = re.compile(r"<br\s*/?>", re.I)
_RE_MD_TAG = re.compile(r"</?(?:div|p|span|em|strong|b|i|u|sup|sub)\b[^>]*>", re.I)


def _clean_line(line: str) -> str:
    """去 Markdown 行内标记，保留文本。

    **性能（2026-12-08 实测）**：这 6 个正则原先是**函数内字面量**，
    每次调用都要走 `re.sub` → `re._compile` → 查 `re._cache`。
    全量语料 151 篇 × 约 2600 行 = **39 万次调用**，cProfile 显示
    `re.sub` 占 4.45s、其中 `_compile` 占 2.0s、**242 万次编译尝试**
    （6 × 39 万，绝大多数是缓存查找而非命中路径上的快速返回）。

    改为模块级预编译后：每条正则只编译一次，`_clean_line` 直接调 `pattern.sub`。
    **输出逐位不变**（同一 pattern、同一 flags、同一替换串），
    由 `tests/compendium_rag/test_corpus.py` 的既有断言与
    `test_clean_line_matches_literal_regex` 共同锁定。
    """
    t = line.strip()
    t = _RE_MD_BOLD.sub(r"\g<x>", t)      # 残留加粗
    t = _RE_MD_ITALIC.sub(r"\g<x>", t)
    t = _RE_MD_CODE.sub(r"\g<x>", t)
    t = _RE_MD_LINK.sub(r"\g<x>", t)      # 链接取文字
    t = _RE_MD_BR.sub("\n", t)
    t = _RE_MD_TAG.sub("", t)
    return t.strip()


def _strip_episode_no(t: str) -> tuple[str, str]:
    """``11401 · 空中戏法`` → ``("空中戏法", "11401")``；无编号时返回原串与空串。"""
    m = RE_EPISODE_NO.match(t)
    if not m:
        return t.strip(), ""
    return t[m.end():].strip(), m.group("no")


def _split_title(t: str) -> tuple[str, str]:
    """把 H1 标题拆成 (编号, 标题)。

    新版 ``# 114 · 应门者`` → ``("114", "应门者")``；
    旧版 ``# 此即明日``      → ``("", "此即明日")``。
    """
    m = RE_EPISODE_NO.match(t)
    if m:
        return m.group("no"), t[m.end():].strip()
    return "", t.strip()


def parse_chapter(path: Path, category: str, doc_id: str) -> Chapter | None:
    """解析单篇 .md → Chapter（同时兼容旧版 chapter_edition 与新版 reader_linked）。

    两种格式的**结构差异**决定了这个函数的形状：

    - 旧版：``## Part`` 是 Part，``### 序章0-1 `script N``` 是 scene。
    - 新版：``## 11401 · 单元名`` 是 scene，``### 段落 1 · `script N``` 是单元内的
      分段（**并入同一 scene，不各自成为 scene**），``### 小径 · 名`` 是夹带的
      小场景（**单独成为一个 scene**，因为它是玩家侧的另一段剧情）。

    判定方式：**看 H2 是否带 ``编号 · `` 前缀**。新版 H2 一律有（1636/1636），
    旧版 H2 一律是 ``Part N · 名`` 或 ``目录``，不会匹配 ``^\\d{3,}\\s*·``。
    这比"目录名判断"稳，因为同一份代码要能读两代语料做回归对比。
    """
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if not lines or not RE_H1.match(lines[0]):
        return None
    h1 = RE_H1.match(lines[0]).group("t")
    h1_no, h1_title = _split_title(h1)
    ch = Chapter(doc_id=doc_id, title=h1_title, category=category,
                 source_file=path.name, chapter_id=h1_no)

    # 头部元信息（H1 到第一个 `---` 或第一个 `## ` 之间）
    head_end = next((i for i, line in enumerate(lines)
                     if RE_HR.match(line.strip()) or RE_H2.match(line.strip())), 0)
    for line in lines[1:head_end]:
        s = line.strip().lstrip("-").strip()
        if s.startswith("章节 ID"):
            ch.chapter_id = s.split("：", 1)[-1].strip().strip("`")
        elif s.startswith("剧情单元"):
            ch.units = s.split("：", 1)[-1].strip().strip("`")

    in_nav = False
    in_toc = False
    in_body = False          # 新版：处于 <!-- reader-body:start/end --> 之间
    in_details = False       # 新版：处于 <details>…</details>（client-body 重复区）
    # 整篇是否带 reader-body 标记：不带时必须关掉「区外跳过」门禁，
    # 否则这 2 篇（28101 / 316001）会被解析成空篇而静默丢失。
    has_body_markers = "reader-body:start" in raw
    part: Part | None = None
    scene: Scene | None = None

    def ensure_part() -> Part:
        nonlocal part
        if part is None:
            # 新版没有 Part 层：整章自成一个匿名 Part，Part 位保留以复用旧 API
            part = Part(title="")
            ch.parts.append(part)
        return part

    def ensure_scene() -> Scene:
        nonlocal scene
        p = ensure_part()
        if scene is None:
            scene = Scene(title="", script_id="")
            p.scenes.append(scene)
        return scene

    def add(kind: str, speaker: str, text: str) -> None:
        ensure_scene().turns.append(Turn(kind, speaker, text))

    for raw_line in lines[head_end:]:
        line = raw_line.rstrip()
        s = line.strip()

        # ── 折叠区：正文行跳过，但**结构行（H3 分节/小径）仍要读** ──
        # 实测新版 1,045 个 H3 全部落在 client-body 内、reader-body 内为 0：
        # 上游把「分节结构」与「旧版正文」一起放进了 <details> 折叠区。
        # 若整段跳过，148 篇会丢掉全部 `script NNNNNN`（`script_id` 100% 为空）
        # 与 `小径` 段落边界。故这里**只放行 H3 结构行**，其余正文行跳过
        # （它们是 reader-body 的重复收录，收了就是同一段剧情入库两遍）。
        # 注：H2（剧情单元）在新版位于折叠区**之外**，不需要在此放行。
        if RE_DETAILS_OPEN.match(s):
            in_details = True
            continue
        if in_details:
            if RE_DETAILS_CLOSE.match(s):
                in_details = False
                continue
            if not RE_H3.match(s):
                continue
            # H3 结构行：继续走下方统一的 H3 处理分支

        # ── 正文区开关 ──
        if RE_BODY_START.match(s):
            in_body = True
            continue
        if RE_BODY_END.match(s):
            in_body = False
            continue

        # 导航块（成对跳过，避免中间的链接行漏进正文）
        if RE_NAV_MARK.search(s):
            in_nav = "start" in s
            continue
        if in_nav:
            continue

        if not s:
            continue
        if RE_ANCHOR.match(s):
            continue
        s = RE_COMMENT.sub("", s).strip()
        if not s:
            continue

        # 目录区：从 `## 目录` 到下一个 `##` 或 `---`
        if RE_TOC_HEAD.match(s):
            in_toc = True
            continue
        if in_toc:
            if RE_H2.match(s) or RE_HR.match(s):
                in_toc = False
            else:
                continue
        if RE_HR.match(s):
            continue

        m2 = RE_H2.match(s)
        if m2:
            t = m2.group("t")
            no, name = _split_title(t)
            if no:
                # 新版：H2 就是剧情单元（scene）。编号即 units 的天然主键。
                part = Part(title="")
                ch.parts.append(part)
                sc = Scene(title=name or no, script_id="")
                part.scenes.append(sc)
                scene = sc
                if not ch.chapter_id:
                    ch.chapter_id = no[:3] if len(no) > 3 else no
            else:
                # 旧版：H2 是 Part
                part = Part(title=t)
                ch.parts.append(part)
                scene = None
            continue

        m3 = RE_H3.match(s)
        if m3:
            t = m3.group("t")
            sid = ""
            ms = RE_SCRIPT_SUFFIX.search(t)
            if ms:
                sid = ms.group("sid")
                t = RE_SCRIPT_SUFFIX.sub("", t)
            t = t.strip()
            if RE_TRAIL_HEAD.match(t):
                # 新版小径：**单独成一个 scene**（玩家侧的另一段剧情，
                # 与所属单元正文并列而非其子节）。标题去掉 `小径 · ` 前缀。
                sc = Scene(title=RE_TRAIL_HEAD.sub("", t).strip() or "小径",
                           script_id=sid)
                ensure_part().scenes.append(sc)
                scene = sc
            elif scene is not None and (RE_PARA_NO.match(t) or sid):
                # 新版段落：同一 scene 内的分节（`段落 1 · script N`）。
                # **不新建 scene**——否则一个 25 单元的章会炸成上百个碎片 scene，
                # 分块边界与 script_id 归属都会错。
                if sid and not scene.script_id:
                    scene.script_id = sid
            else:
                # 旧版：H3 是 scene
                sc = Scene(title=t, script_id=sid)
                ensure_part().scenes.append(sc)
                scene = sc
            continue

        if RE_H1.match(s):          # 多余的 H1，忽略
            continue

        # ── 以下为内容行 ──
        # 新版正文区之外的行（章宣传语、小径道具说明）不是台词。
        # 只有 `- 元素：` 这类元信息在区外也允许，但它们也不该进 turns，
        # 因此区外**一律跳过**。
        #
        # 例外：少数篇目（实测 2 篇：`28101-于洪流中`、`316001-伊芙琳玩法剧情`）
        # 全文没有 reader-body 标记，正文直接裸放在 H2 之下。若一刀切按区外跳过，
        # 这两篇会被解析成 0 轮次而整篇丢失。故**整篇无 reader-body 时关闭门禁**。
        if not in_body and _is_reader_linked(path) and has_body_markers:
            continue

        if not s.strip("-* \t"):
            continue

        # Markdown 分隔线 `***`：不是台词（新版正文区 2,443 行）
        if RE_STARS.match(s):
            continue

        # 小径元信息行 `- 元素：`1140101`` / `- 说明：…` / `- 操作：…`
        if RE_TRAIL_META.match(s):
            continue

        # 对话（新版冒号在 ** 内，旧版在 ** 外）
        md = RE_DIALOGUE_OUT.match(s) or RE_DIALOGUE_IN.match(s)
        if md:
            tx = _clean_line(md.group("tx"))
            sp = clean_speaker(_clean_line(md.group("sp")))
            if sp:
                # 台词内容整体是制作备注的（`**助理希曼**：场景-…-走廊`）丢弃；
                # 但以关键词+逗号开头的**真台词**保留（in_dialogue=True）
                if tx and is_production_note(tx, in_dialogue=True):
                    continue
                add("dialogue", sp, tx)
                continue

        # 制作备注 / 转场标记：丢弃（非正典）
        if is_production_note(s):
            continue

        # 引用行：副标题 / 标题卡 / 选项 / 普通引用
        mq = RE_QUOTE.match(s)
        if mq:
            t = _clean_line(mq.group("t"))
            if not t:
                continue
            # 新版标题卡 `> **标题卡：** 星`
            m2c = RE_TITLE_CARD2.match(s)
            if m2c:
                add("title_card", "", _clean_line(m2c.group("t")))
                continue
            # 副标题：单元摘要，不是台词；丢弃（与旧版 chunker 的
            # `_merge_small` 注释一致：这类行单开块必然抽出 0 实体）
            if RE_SUBTITLE.match(s):
                continue
            # 选项：玩家选择支，是真实剧情内容 → 记为 quote
            mo = RE_OPTION.match(s)
            if mo:
                body = _clean_line(mo.group("t"))
                if body:
                    add("quote", "", body)
                continue
            mt = RE_TITLE_CARD.match(t)
            if mt:
                add("title_card", "", mt.group("t").strip())
            else:
                add("quote", "", t)
            continue

        # 列表项兜底：`- xxx` / `1. xxx`
        s2 = re.sub(r"^(?:[-*+]\s+|\d+\.\s+)", "", s).strip()
        if not s2:
            continue
        add("narration", "", _clean_line(s2))

    # 去掉空壳 scene / part
    kept: list[Part] = []
    for p in ch.parts:
        p.scenes = [s for s in p.scenes if s.turns]
        if p.scenes:
            kept.append(p)
    ch.parts = kept
    if not ch.parts:
        return None
    if not ch.chapter_id:
        ch.chapter_id = h1_no
    return ch


def _is_reader_linked(path: Path) -> bool:
    """该文件是否属于新版 ``story_reader_linked`` 语料（决定是否启用正文区门禁）。"""
    return "story_reader_linked" in path.parts


def doc_id_for(category: str, path: Path) -> str:
    """稳定 doc_id：``<category>__<文件名主干>``（不含扩展名）。"""
    stem = re.sub(r"[^\w\u4e00-\u9fff·]+", "_", path.stem).strip("_")
    return f"{category}__{stem}"


def load_corpus(source_dir: Path, categories: tuple[str, ...]) -> list[Chapter]:
    """按分类加载全部篇目。"""
    out: list[Chapter] = []
    for cat in categories:
        d = source_dir / cat
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            ch = parse_chapter(p, cat, doc_id_for(cat, p))
            if ch is not None:
                out.append(ch)
    return out


def corpus_stats(chapters: list[Chapter]) -> dict:
    """语料统计（用于报告与回归对比）。"""
    by_cat: dict[str, dict] = {}
    total_chars = 0
    total_turns = 0
    speakers: dict[str, int] = {}
    kinds: dict[str, int] = {}
    for ch in chapters:
        c = by_cat.setdefault(ch.category, {"chapters": 0, "turns": 0, "chars": 0})
        c["chapters"] += 1
        for p in ch.parts:
            for s in p.scenes:
                for t in s.turns:
                    c["turns"] += 1
                    total_turns += 1
                    n = len(t.text)
                    c["chars"] += n
                    total_chars += n
                    kinds[t.kind] = kinds.get(t.kind, 0) + 1
                    if t.is_dialogue and t.speaker:
                        speakers[t.speaker] = speakers.get(t.speaker, 0) + 1
    return {
        "chapters": len(chapters),
        "turns": total_turns,
        "chars": total_chars,
        "by_category": by_cat,
        "turn_kinds": kinds,
        "distinct_speakers": len(speakers),
        "top_speakers": sorted(speakers.items(), key=lambda kv: -kv[1])[:30],
    }


# ── 序列化（corpus.json 落盘 / 复现）──

def chapter_to_dict(ch: Chapter) -> dict:
    return {
        "doc_id": ch.doc_id,
        "title": ch.title,
        "category": ch.category,
        "source_file": ch.source_file,
        "chapter_id": ch.chapter_id,
        "units": ch.units,
        "parts": [
            {"title": p.title,
             "scenes": [{"title": s.title, "script_id": s.script_id,
                         "turns": [asdict(t) for t in s.turns]} for s in p.scenes]}
            for p in ch.parts
        ],
    }


def chapter_from_dict(d: dict) -> Chapter:
    ch = Chapter(doc_id=d["doc_id"], title=d["title"], category=d["category"],
                 source_file=d.get("source_file", ""),
                 chapter_id=d.get("chapter_id", ""), units=d.get("units", ""))
    for p in d.get("parts", []):
        pt = Part(title=p.get("title", ""))
        for s in p.get("scenes", []):
            sc = Scene(title=s.get("title", ""), script_id=s.get("script_id", ""))
            for t in s.get("turns", []):
                sc.turns.append(Turn(t.get("kind", "narration"),
                                     t.get("speaker", ""), t.get("text", "")))
            pt.scenes.append(sc)
        ch.parts.append(pt)
    return ch


def save_corpus(chapters: list[Chapter], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "compendium_rag.corpus/v1",
        "stats": corpus_stats(chapters),
        "chapters": [chapter_to_dict(c) for c in chapters],
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_corpus_json(path: Path) -> list[Chapter]:
    d = json.loads(path.read_text(encoding="utf-8"))
    return [chapter_from_dict(c) for c in d.get("chapters", [])]


def corpus_fingerprint(chapters: list[Chapter]) -> str:
    """语料内容指纹：用于判断图谱/索引是否与语料同源。"""
    h = hashlib.sha256()
    for ch in sorted(chapters, key=lambda c: c.doc_id):
        h.update(ch.doc_id.encode("utf-8"))
        for p in ch.parts:
            for s in p.scenes:
                for t in s.turns:
                    h.update(t.kind.encode("utf-8"))
                    h.update(t.speaker.encode("utf-8"))
                    h.update(t.text.encode("utf-8"))
    return h.hexdigest()[:16]
