"""语料解析测试：Compendium 简体中文 Markdown → 结构化 Chapter。

覆盖真实数据形态（说话人标记 / 旁白 / 标题卡 / 制作备注 / 导航区）。

**2026-12-14 语料重构**：上游把
``readable/story_zh_CN_chapter_edition``（151 篇，旧格式）替换为
``readable/story_reader_linked/zh-CN``（147 篇，国服 4.1 基线，新格式）。
本文件里所有硬编码的篇目名与计数都已同步到新语料；解析器本身**两代格式都支持**，
因此不再用 ``pytest.skip`` 掩盖篇目缺失——取不到样例应当直接失败，
否则格式回归会被静默跳过（这正是本次重构暴露出的测试脆弱点）。
"""
from __future__ import annotations

import pytest

from compendium_rag import corpus as C

# 新语料里用于取样的代表篇目
PROLOGUE = ("mainline", "301-此即明日.md")      # 旧版 000-此即明日
MAINLINE_114 = ("mainline", "114-应门者.md")     # 新版特有（含 小径 / 段落 / 三轮）
ACTIVITY_11101 = ("activity", "11101-雷米特杯失窃案.md")  # 含 client-body 折叠区
ANECDOTE_1901 = ("anecdote", "1901-奥利弗的故事.md")


def _sample(readable_dir, spec):
    cat, name = spec
    p = readable_dir / cat / name
    assert p.exists(), f"取样篇目不存在（语料已变，请同步测试）：{p}"
    ch = C.parse_chapter(p, cat, f"{cat}__{p.stem}")
    assert ch is not None, f"解析失败：{p}"
    return ch


def test_parse_single_chapter_all_parts(readable_dir):
    ch = _sample(readable_dir, PROLOGUE)
    assert ch.title == "此即明日"
    assert ch.category == "mainline"
    assert ch.parts, "应当解析出至少一个 Part"
    assert ch.n_turns() > 50


def test_dialogue_speaker_attribution(readable_dir):
    """`**说话人**：台词` 必须被正确归属——这是图谱关系的依据。

    新版语料把冒号写进 `**` 内（`**报童:** 台词`），旧版写在 `**` 外
    （`**维尔汀**：台词`）。两种都必须解析成 dialogue 且说话人干净。
    """
    for spec in (PROLOGUE, MAINLINE_114, ACTIVITY_11101):
        ch = _sample(readable_dir, spec)
        turns = [t for t in ch.turns if t.is_dialogue]
        assert turns, f"{spec} 应解析出对话行"
        assert all(t.speaker for t in turns), "对话行必须带说话人"
        assert all("**" not in t.speaker for t in turns), "说话人不应残留 markdown 标记"
        assert all(not t.speaker.endswith(":") and not t.speaker.endswith("：")
                   for t in turns), "说话人名不应残留冒号"


def test_new_format_colon_inside_bold(readable_dir):
    """新版 `**报童:** 台词` 形态必须被识别为对话（否则整章退化成旁白）。"""
    ch = _sample(readable_dir, ACTIVITY_11101)
    vals = {t.speaker for t in ch.turns if t.is_dialogue}
    assert "报童" in vals, f"未识别出 `**报童:**` 形态，实际说话人样例：{sorted(vals)[:15]}"


def test_narration_has_no_speaker(readable_dir):
    ch = _sample(readable_dir, PROLOGUE)
    narr = [t for t in ch.turns if t.kind == "narration"]
    assert narr, "应解析出旁白行"
    assert all(t.speaker == "" for t in narr)


def test_navigation_and_toc_excluded(readable_dir):
    """导航块与目录不应污染正文。"""
    for spec in (PROLOGUE, MAINLINE_114):
        ch = _sample(readable_dir, spec)
        joined = "\n".join(t.text for t in ch.turns)
        assert "reading-navigation" not in joined
        assert "返回目录" not in joined
        assert "#episode-" not in joined


def test_client_body_duplicates_dropped(readable_dir):
    """`<details>` 里的 `client-body` 是 reader-body 的**旧版重复收录**，必须丢弃。

    实测 473 对成对单元字符集覆盖率中位 97.4%：收了就是同一段剧情入库两遍，
    抽取预算翻倍且图谱边权重被重复计数。
    """
    p = readable_dir / ACTIVITY_11101[0] / ACTIVITY_11101[1]
    raw = p.read_text(encoding="utf-8")
    assert "<details>" in raw and "client-body:start" in raw, \
        "取样篇目应含折叠区（否则本测试没有意义）"
    ch = _sample(readable_dir, ACTIVITY_11101)
    joined = "\n".join(t.text for t in ch.turns)
    # 折叠区标记与摘要文字都不该出现在正文里
    assert "客户端原文" not in joined
    assert "client-body" not in joined
    assert "<details>" not in joined
    # 同一句台词不应被记录两次（抽样一条出现在折叠区的句子）
    lines = [t.text for t in ch.turns if t.is_dialogue]
    dup = [x for x in set(lines) if lines.count(x) > 1 and len(x) > 20]
    assert len(dup) < max(3, len(lines) * 0.01), \
        f"重复台词过多（疑似 client-body 未去重）：{dup[:5]}"


def test_reader_body_gate_excludes_chapter_blurb(readable_dir):
    """正文区之外的章宣传语不得入库。

    `11101` 头部有「无数细小巧合碰撞出的街头喜剧 / 肥皂泡哲学、奇妙道具与怪盗」，
    这类行在 reader-body 之外，是宣传语而非台词。
    """
    ch = _sample(readable_dir, ACTIVITY_11101)
    joined = "\n".join(t.text for t in ch.turns)
    assert "无数细小巧合碰撞出的街头喜剧" not in joined
    assert "肥皂泡哲学" not in joined


def test_production_notes_dropped(readable_dir):
    """制作/美术备注非正典台词，必须剔除。"""
    ch = _sample(readable_dir, PROLOGUE)
    joined = "\n".join(t.text for t in ch.turns)
    assert "氛围图" not in joined
    assert not any(t.text.strip().startswith("音效-") for t in ch.turns)


@pytest.mark.parametrize("line", [
    "场景-黑屏",
    "场景-暴风雨中的船舷（复用序章星锑的船）",
    "氛围图1-电击椅子上的伊索尔德。伊索尔德不露出眼睛被束缚在椅子上。",
    "氛围图3：37面无表情，咬着星锑的头，星锑表情痛苦。（见右图）",
    "氛围图4（复用）：传道者神庙外矗立的正十二面体形状的真理之石。",
    "音效-掌声（热情的）",
    "音效、特效-有灵体出现的感觉",
    "音效/特效-那种纸上有标注的感觉",
    "翻页特效-滤镜关闭",
    "特效关闭，氛围图结束",
    "浮窗",
    "特效",
    "氛围图",
    "视频结束",
    "浮窗道具收起",
    "黑屏",
    "接过小皮箱音效",
    "鹭鸶剪神秘术特效",
    "浮窗，大一点（或许画大点直接当氛围图用？）-世界地图-临界点预测图。",
    "黑屏，有海潮拍案的音效，这一节前面为梦境，需要带一个回忆特效框",
    "场景加载-阅读状态。理想是有一个翻页的特效，然后场景变为线稿。",
    "动画-6的调和卷轴，一边摊开，一边升起，出现内部金色的几何图形。",
    "剧情场景-岛屿-沙滩-炮火轰炸版本",
    "剧场场景-拉普拉斯科算中心-走廊",
    "场景-拉普拉斯科算中心-走廊",
])
def test_production_note_forms_detected(line):
    """穷举实测到的备注形态（序号 / 括号 / 冒号 / 顿号 / 变体定语 / 裸词）。"""
    assert C.is_production_note(line) is True, f"应判为备注：{line}"


def test_dialogue_starting_with_keyword_kept():
    """真台词以「关键词+逗号」开头时必须保留（in_dialogue 语境）。

    实测 `**马科尔**：镜头，看过来，这正是本次事件中的人类代表——`
    是台词而非备注；早期规则只看行首关键词，会把这句真对白误删。
    """
    assert C.is_production_note("镜头，看过来，这正是本次事件中的人类代表——",
                                in_dialogue=True) is False
    # 同样的文本出现在旁白（独立行）位置时才判为备注
    assert C.is_production_note("镜头，看过来，这正是本次事件中的人类代表——",
                                in_dialogue=False) is True


def test_dialogue_note_content_dropped(readable_dir):
    """`**助理希曼**：场景-拉普拉斯科算中心-走廊` 这类"台词内容就是备注"应剔除。

    注：`107-孤独之歌` 里「场景-拉普拉斯科算中心-走廊」与裸地点名
    「拉普拉斯科算中心-走廊」**均只出现在 client-body 折叠区**（实测确认），
    故新版语料里两者都不该入库——本测试改为断言"备注形态不漏、真台词仍在"。
    """
    ch = _sample(readable_dir, ("mainline", "107-孤独之歌.md"))
    texts = [t.text for t in ch.turns]
    # 备注形态（带「场景-」前缀）全部剔除
    assert not [t for t in texts if t.startswith("场景-拉普拉斯科算中心-走廊")]
    assert not [t for t in texts if t.startswith("剧情场景-")]
    assert not [t for t in texts if t.startswith("剧场场景-")]
    # 同篇真台词仍在
    assert len([t for t in ch.turns if t.is_dialogue]) > 100


@pytest.mark.parametrize("line", [
    # 运镜描述：与真旁白形态不可区分，刻意保留（保守取舍，见 is_production_note 文档）
    "镜头向下滑，露出阿夫西维的手和他的画纸，他在画粗略的简笔画",
    "镜头聚焦到字上，字逐渐淡去，画面只剩下淡黄色的纸张纹路。",
    "镜头逐渐拉近，聚焦在雕塑上，抱着矿锄的北极熊塑像伸着爪子",
])
def test_camera_direction_intentionally_kept(line):
    """运镜描述是**有意识的保留**，不是漏判——这条测试锁住该设计决策。"""
    assert C.is_production_note(line) is False


@pytest.mark.parametrize("line", [
    # 真旁白：关键词在句中或句尾，绝不能误删
    "乔治橡树生长于七百年前，它以一个长辈的身份，迎送了每一年学校的巡礼演出。",
    "茫然的乐手抬起头来。高台上的身影陌生而冷冽，这显然无关任何一场精心彩排的演出。",
    "梁月从披风下掏出自己的SPF-Ⅰ型便携联络装置，简单操作两下后，将上面的界面展示给波蒂埃。",
    "孤立无援地走在危机四伏的迷宫里，并不是探险家想象中的科考场景。",
    "**维尔汀**：我好像见过这个场景……就在……我——",
    "所有人像电影慢镜头一样转身，睁大了双眼。",
    "我们在其中演出，塑造接近无重力的、充满想象的、不可捉摸的世界。",
])
def test_narration_with_keyword_kept(line):
    """含关键词的**真旁白/台词**必须保留——防止规则过度删除正文。"""
    assert C.is_production_note(line) is False, f"误判正文为备注：{line}"


def test_no_production_notes_leak_in_full_corpus(readable_dir):
    """全量语料抽检：解析结果里不应残留备注形态的行（对话语境用 in_dialogue）。"""
    chapters = C.load_corpus(readable_dir, ("mainline", "activity"))
    leaked = []
    for ch in chapters:
        for t in ch.turns:
            s = t.text.strip()
            if t.is_dialogue:
                continue          # 台词内容已被 parse 阶段按 in_dialogue 规则过滤
            if C.is_production_note(s):
                leaked.append(f"{ch.doc_id}: {s[:60]}")
    assert not leaked, f"残留备注 {len(leaked)} 行，例如：{leaked[:5]}"


def test_script_id_extracted(readable_dir):
    """H3 尾部 `script NNNNNN` 应成为 scene 的 script_id。"""
    ch = _sample(readable_dir, PROLOGUE)
    ids = [s.script_id for pt in ch.parts for s in pt.scenes]
    assert any(ids), "应至少解析出一个 script_id"
    assert all(i.isdigit() for i in ids if i)


def test_title_card_kind(readable_dir):
    """标题卡必须识别为 title_card 且标记被剥离。

    旧版是 `> 【标题卡】星`，新版是 `> **标题卡：** 星`（冒号在 `**` 内）。
    取样用活动篇目：标题卡主要出现在活动/轶事里（42 篇含之），
    主线序章 `301` 的标题卡在 client-body 折叠区（按去重策略丢弃）。
    """
    for spec in (ACTIVITY_11101, ANECDOTE_1901):
        ch = _sample(readable_dir, spec)
        cards = [t for t in ch.turns if t.kind == "title_card"]
        assert cards, f"{spec} 应识别出标题卡"
        assert all("【标题卡】" not in t.text for t in cards), "标记应被剥离"
        assert all("**标题卡" not in t.text for t in cards), "标记应被剥离"


def test_metadata_header_parsed(readable_dir):
    """头部元信息：`- 剧情单元：`6`` 与 H1 编号都要进 Chapter。

    重构后序章编号从 `000` 变为 `301`（新版 `# 301 · 此即明日`）。
    """
    ch = _sample(readable_dir, PROLOGUE)
    assert ch.chapter_id == "301"
    assert ch.units == "6"
    assert ch.title == "此即明日"


def test_all_chapters_parse(readable_dir):
    """全量语料必须全部可解析（不允许静默丢篇）。

    2026-12-14 重构后：147 篇 / 1631 单元。计数写死是有意的——
    上游增删篇目时应当**显式更新这个数字**，而不是让测试自动跟随，
    否则"少解析了 20 篇"会和"上游加了 20 篇"无法区分。
    """
    cats = ("mainline", "activity", "character", "anecdote", "other", "trails")
    chapters = C.load_corpus(readable_dir, cats)
    assert len(chapters) == 147, f"期望 147 篇，实际 {len(chapters)}"
    assert all(c.n_turns() > 0 for c in chapters)
    assert all(c.doc_id for c in chapters)
    # 单元（scene）总数：1631 = 1622 剧情单元 + 9 小径单元
    n_scenes = sum(len(p.scenes) for c in chapters for p in c.parts)
    assert n_scenes >= 1600, f"scene 数量异常偏少：{n_scenes}"


def test_script_id_mostly_non_empty(readable_dir):
    """`script NNNNNN` 必须被解析出来。

    新版把 `### 段落 N · `script NNNNNN`` 放在 `<details>` 折叠区内，
    若整段跳过折叠区，`script_id` 会 100% 为空——那是静默的数据退化。
    """
    cats = ("mainline", "activity", "character", "anecdote", "other", "trails")
    chapters = C.load_corpus(readable_dir, cats)
    scenes = [s for c in chapters for p in c.parts for s in p.scenes]
    with_id = [s for s in scenes if s.script_id]
    assert len(with_id) >= 150, f"带 script_id 的 scene 过少：{len(with_id)}/{len(scenes)}"
    assert all(s.script_id.isdigit() for s in with_id)


def test_doc_id_unique(readable_dir):
    cats = ("mainline", "activity", "character", "anecdote", "other", "trails")
    chapters = C.load_corpus(readable_dir, cats)
    ids = [c.doc_id for c in chapters]
    assert len(ids) == len(set(ids)), "doc_id 必须唯一"


def test_corpus_stats_shape(readable_dir):
    chapters = C.load_corpus(readable_dir, ("mainline",))
    st = C.corpus_stats(chapters)
    assert st["chapters"] == 18
    assert st["turns"] > 20_000
    assert st["distinct_speakers"] > 100
    assert st["turn_kinds"]["dialogue"] > 0


def test_fingerprint_deterministic(readable_dir):
    a = C.load_corpus(readable_dir, ("mainline",))
    b = C.load_corpus(readable_dir, ("mainline",))
    assert C.corpus_fingerprint(a) == C.corpus_fingerprint(b)


def test_fingerprint_changes_with_content(mini_chapters):
    fp1 = C.corpus_fingerprint(mini_chapters)
    mini_chapters[0].parts[0].scenes[0].turns[0].text += "（改动）"
    assert C.corpus_fingerprint(mini_chapters) != fp1


def test_corpus_roundtrip(mini_chapters, tmp_path):
    p = tmp_path / "corpus.json"
    C.save_corpus(mini_chapters, p)
    back = C.load_corpus_json(p)
    assert len(back) == len(mini_chapters)
    assert C.corpus_fingerprint(back) == C.corpus_fingerprint(mini_chapters)


@pytest.mark.parametrize("name,expected", [
    ("？？？", True), ("众人", True), ("市民观众Ⅰ", True),
    ("维尔汀", False), ("星锑", False), ("十四行诗", False),
])
def test_generic_speaker_detection(name, expected):
    assert C.is_generic_speaker(name) is expected
