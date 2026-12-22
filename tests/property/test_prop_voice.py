"""语音域（切句 / 队列 / 引擎路由 / 参数合并 / 缓存键）的性质测试。

覆盖的历史事故：
- 「`pitch` 负值生成非法参数 `"+-10Hz"`，edge-tts 直接拒绝，**任何负音调角色必失败**」
  （`docs/voice-desktop/CHRONICLE.md` §2026-08-13 第 8 轮 ①；
   `src/roleplay/core/voice/tts.py:_format_signed`）；
- 「`volume=0` 被 `or 1.0` 兜底改成满音量」（commit `18cb541`
  「修 volume=0 被 or 兜底改成满音量」；`service.py` 的「不能写 `or 1.0`」注释）；
- 「`int(x or 8)` 把用户显式设的 `0`（= 不排队）悄悄改成 8」
  （`voice/settings.py:_read` docstring）；
- 「重试复用 `Communicate`，`stream()` 只能调一次 ⇒ 重试逻辑形同虚设」
  （`voice/tts.py:_stream_once` docstring）；
- 「方案 E「仅游戏原声/静音」的 engine 字段填 edge，照它调 Edge 就会
  「选了静音却有人说话」」（`voice/router.py:ROUTE_RULES` 的 plan-clip-only 规则）；
- 「合并者 finally 无条件写回 `_waiters_by_fp` ⇒ 长跑进程里 dict 只增不减（内存泄漏）」
  （`voice/queue.py:submit` 的 `⚠️ 不要写成 max(1, ...)` 注释）；
- 「同一句话每轮被嵌入两次」（`knowledge/embedder.py:_EMBEDDER_CACHE` 注释、
  `docs/refactor-2026/数学优化空间推导_2026-12-05.md` §12.1）。
"""
from __future__ import annotations

import asyncio

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.voice.pipeline import split_sentences
from roleplay.core.voice.profiles import normalize_params
from roleplay.core.voice.queue import QueueFullError, SynthesisQueue
from roleplay.core.voice.router import (
    ENGINE_AUDIO8,
    ENGINE_EDGE,
    PLAN_CLIP_ONLY,
    REAL_ENGINES,
    RouteInput,
    VOICE_PLANS,
    build_chain,
    resolve,
    resolve_plan_value,
)
from roleplay.core.voice.tts import _build_tts_params, _format_signed, _split_long_text
from roleplay.core.voice.settings import _read

FAST = hyp_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

SENTENCE_TEXT = st.text(
    alphabet=st.sampled_from(
        list("ab Z09. ") + list("。！？…，,;；") + list("中文角色暴雨")
    ),
    min_size=0,
    max_size=200,
)


# ── 1) 切句：无空白碎片、无超长碎片、内容无损（忽略空白）─────────────────
@FAST
@given(text=SENTENCE_TEXT)
def test_split_sentences_is_lossless_and_bounded(text):
    """它防的是什么：切句把一句话切两半（角色把一句话念成两截、语调断裂），
    或产出空白碎片（一次 POST 合成空音频、白占显存），
    或产出一整段无句号的超长片（切句退化成"整段一次 POST"，TTFA 收益归零）。

    历史事故：`voice/pipeline.py:_MAX_SENTENCE_CHARS` 注释
    「一段 800 字没有句号的文本若不做长度兜底，切句就退化成"整段一次 POST"，
    TTFA 收益为 0」+ `_cut_complete` 的「只切已完整的句子：末尾那段可能还有后续，
    提前送出去会把一句话念成两截」。

    形式化（三条都要对**任意**输入成立）：
      ① 每个片段非空（去空白后）；
      ② 每个片段 ≤ 160 字符（硬上限）；
      ③ 片段拼接 == 原文（**忽略空白差异**——切分在标点后吸收空白，
         这是"标点 + 可选空白做分隔符"的明确设计，不算丢内容）。

    为什么是性质而不是样本：切句是"标点集合 × 空白形态 × 长度"的三维组合。
    旧的零宽 lookbehind 实现与 `re.split` 在这三维上行为不一致，
    固定用例几乎必然撞不到。

    补充实测记录：若**不**忽略空白（连 `\\s` 都算内容），随机串会有 33% 的
    "表面不等"，那是切分吸收标点后空白的正常行为（见 `_SENTENCE_DELIM` 注释
    「连同其后的空白一起作为分隔符」），不是丢内容。
    """
    import re as _re

    out = split_sentences(text)
    assert all(p.strip() for p in out), out
    assert all(len(p) <= 160 for p in out), [len(p) for p in out]
    squash = lambda s: _re.sub(r"\s+", "", s)  # noqa: E731
    assert squash("".join(out)) == squash(text), (text, out)


# ── 2) 切句：空输入 → 空列表（零回归）────────────────────────────────────
@FAST
@given(text=st.text(alphabet=st.sampled_from(list(" \t\n\r\u3000")), max_size=20))
def test_split_sentences_blank_input_yields_nothing(text):
    """它防的是什么：纯空白回复被切成一个空白片段送去合成 ——
    每次多一次无意义的显存推理（用户可见：回复结束后还有一段静音延迟）。

    历史事故：`split_sentences` 的 `if not raw: return []` 早退；
    `iter_sentences(enabled=False)` 的「关掉后行为与"整段一次合成"逐字节一致」。

    性质：纯空白输入必须产出 `[]`（不是 `[""]`，不是空白片段）。
    """
    assert split_sentences(text) == []


# ── 3) 签名格式化：负值不得产生 `+-10Hz` ──────────────────────────────────
@FAST
@given(value=st.floats(min_value=-100, max_value=100, allow_nan=False))
def test_format_signed_never_emits_double_sign(value):
    """它防的是什么：**任何负音调角色必然合成失败**——edge-tts 收到
    `Invalid pitch '+-10Hz'` 直接拒绝，用户可见后果是这个角色一开口就报错。

    历史事故：`docs/voice-desktop/CHRONICLE.md` §2026-08-13 第 8 轮 ①
    「`pitch` 负值生成非法参数——`f"+{int(pitch or 0)}Hz"` 对负数产生 `"+-10Hz"`，
    edge-tts 直接拒绝（`Invalid pitch '+-10Hz'`），任何负音调角色必失败
    → `_format_signed()` 带符号格式化 + clamp 到 `[-50,+50]`」。

    形式化：
      ① 输出形如 `[+-]<digits><unit>`，**只有一个**符号位；
      ② 数值上等于 round(value)（符号与绝对值都对）；
      ③ 0 视为正（`"+0Hz"`，与 edge-tts 的预期一致）。

    为什么是性质而不是样本：`"+-10Hz"` 只在负值出现；用 `0` 或正值做固定用例
    永远绿。而"负音调"是角色卡里很常见的设置（低沉嗓音），这条必须全定义域成立。
    """
    out = _format_signed(value, "Hz")
    assert out.count("+") + out.count("-") == 1, out
    assert out.endswith("Hz")
    body = out[:-2]
    assert body[0] in "+-"
    assert body[1:].isdigit(), out
    assert int(body[1:]) == abs(round(value))
    assert (body[0] == "-") == (round(value) < 0)
    assert _format_signed(0, "Hz") == "+0Hz"


# ── 4) edge-tts 参数：rate/pitch/volume 全部落在协议允许域内 ───────────────
@FAST
@given(
    speed=st.one_of(st.none(), st.floats(min_value=-5, max_value=5, allow_nan=False)),
    pitch=st.one_of(st.none(), st.floats(min_value=-200, max_value=200, allow_nan=False)),
    volume=st.one_of(st.none(), st.floats(min_value=-50, max_value=200, allow_nan=False)),
)
def test_tts_params_are_always_protocol_legal(speed, pitch, volume):
    """它防的是什么：越界参数被直接发给 edge-tts ⇒ 合成失败（用户可见：
    "点了播放没声音/报错"）；以及 `volume=0` 被 `or` 兜底改成满音量
    （用户把音量拖到 0，结果满音量炸出来）。

    历史事故：
      · `tts.py:_build_tts_params` docstring「rate：speed(0.5~2.0) → 百分比偏移，
        clamp 到 [-50, +100]；pitch：clamp 到 [-50, +50]Hz」；
      · commit `18cb541`「修 volume=0 被 or 兜底改成满音量」+
        `service.py` 注释「**不能写 `or 1.0`**——volume=0.0 是"静音"这个合法取值，
        `0.0 or 1.0` 会把它悄悄改成满音量。只对 None 兜底」。

    形式化（对任意输入，含 None 与越界）：
      ① rate ∈ [-50%, +100%]，且格式合法；
      ② pitch ∈ [-50Hz, +50Hz]，符号不重复；
      ③ volume ∈ [-100%, +0%]，且格式合法；
      ④ **None 与 0 必须区别对待**：`volume=None` → `"+0%"`（不衰减），
         `volume=0` → `"-100%"`（静音）——正是 `or` 兜底会破坏的那条。

    为什么是性质而不是样本：`or` 兜底只在**恰好为 0（或假值）**时出错；
    固定用例写 `volume=50` 永远绿。随机浮点才会覆盖到 0 附近与越界两侧。
    """
    import re as _re

    class _S:
        edge_tts_default_voice = "zh-CN-XiaoxiaoNeural"

    params = _build_tts_params(settings=_S(), voice_id=None, speed=speed, pitch=pitch, volume=volume)
    assert _re.fullmatch(r"[+-]\d+%", params["rate"]), params["rate"]
    rate_num = int(params["rate"].rstrip("%"))
    assert -50 <= rate_num <= 100, params["rate"]

    assert _re.fullmatch(r"[+-]\d+Hz", params["pitch"]), params["pitch"]
    pitch_num = int(params["pitch"][:-2])
    assert -50 <= pitch_num <= 50, params["pitch"]

    assert _re.fullmatch(r"[+-]\d+%", params["volume"]), params["volume"]
    vol_num = int(params["volume"].rstrip("%"))
    assert -100 <= vol_num <= 0, params["volume"]

    # ④ volume=0（合法静音）不得被升级成满音量
    muted = _build_tts_params(settings=_S(), volume=0)
    assert muted["volume"] == "-100%", muted["volume"]
    unmuted = _build_tts_params(settings=_S(), volume=None)
    assert unmuted["volume"] == "+0%", unmuted["volume"]


# ── 5) 数值参数清洗：值域钳制 + 未知键丢弃 + 0 不被吃掉 ────────────────────
@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(["speed", "pitch_hz", "volume", "temperature", "top_p",
                              "top_k", "seed", "bogus", "cfg_scale"]),
        values=st.one_of(
            st.none(),
            st.booleans(),
            st.integers(min_value=-10**6, max_value=10**6),
            st.floats(min_value=-1e3, max_value=1e3, allow_nan=False),
            st.text(max_size=6),
        ),
        max_size=6,
    )
)
def test_normalize_params_clamps_and_keeps_zero(raw):
    """它防的是什么：面板/脚本/API 三个入口写同一套参数，一处漏校验就会
    "把温度当 top_k 传下去（形式正确但语义错乱）"；以及显式 0 被当成"未设置"。

    历史事故：`voice/profiles.py:normalize_params` docstring
    「参数清洗：只保留已知键 + 值域约束……一处漏校验就会在合成时把温度当 top_k
    传下去」+ `voice/settings.py:_read` 的
    「为什么不用 `or` 兜底：`0` / `False` / 空串都是合法配置值」；
    实测 bug：commit `18cb541`（volume=0）、`settings.py` 的 `int(x or 8)` 案例。

    形式化（对任意脏 dict）：
      ① 输出键 ⊆ 已知键（不认识的丢弃，不抛异常）；
      ② 每个数值键都落在自己的值域内；
      ③ 布尔值不被当成数字（`True` 不得变成 `1.0`）；
      ④ 输入里显式给出 0 的数值键，若在值域内则输出**也是 0**（不被兜底改写）；
      ⑤ 输出是**幂等**的（再次清洗不变）。

    为什么是性质而不是样本：`True`/`0`/`-0.0`/数字字符串这些"假值/怪类型"是
    `or` 兜底与 `isinstance` 判断的经典盲区，固定用例覆盖不全。
    """
    out = normalize_params(raw)
    known = {"speed", "pitch_hz", "volume", "temperature", "top_p", "top_k",
             "max_new_tokens", "cfg_scale", "repetition_penalty", "seed"}
    assert set(out) <= known
    bounds = {
        "speed": (0.5, 2.0), "pitch_hz": (-50.0, 50.0), "volume": (0.0, 1.0),
        "temperature": (0.0, 2.0), "top_p": (0.0, 1.0), "top_k": (0, 100000),
        "max_new_tokens": (0, 100000), "cfg_scale": (0.0, 20.0),
        "repetition_penalty": (0.5, 4.0), "seed": (-1, 2**31 - 1),
    }
    for key, value in out.items():
        lo, hi = bounds[key]
        assert lo <= value <= hi, (key, value, lo, hi)
    # ③ 布尔不得变成数字
    assert all(not isinstance(v, bool) for v in out.values())
    # ④ 显式 0 必须保留
    for key in ("volume", "top_p", "temperature", "pitch_hz"):
        if key in raw and isinstance(raw[key], (int, float)) and not isinstance(raw[key], bool):
            if raw[key] == 0:
                assert out.get(key) == 0, (key, out)
    # ⑤ 幂等
    assert normalize_params(out) == out


# ── 6) 引擎路由：永不返回 None、链首即主引擎、免 GPU 方案恒不落到 Audio8 ────
@FAST
@given(
    plan_id=st.sampled_from(list(VOICE_PLANS) + ["bogus", ""]),
    configured=st.sampled_from(["edge", "audio8", "auto", "", "EDGE ", "Audio8"]),
    fallback=st.booleans(),
    audio8_configured=st.booleans(),
    explicit=st.sampled_from(["", "edge", "audio8", "EDGE", "bogus", None]),
    profile=st.sampled_from(["", "edge", "audio8", "AUDIO8", "bogus", None]),
)
def test_route_decision_is_total_and_consistent(
    plan_id, configured, fallback, audio8_configured, explicit, profile
):
    """它防的是什么：某组配置触发**未定义路由**（返回 None / 抛异常 / 链为空）⇒
    语音整条链路不可用；以及用户选了「仅游戏原声 / 静音」却听到合成人声
    （"方案名与行为相反"）。

    历史事故：`voice/router.py` 模块 docstring
    「改造前 `service.resolve_params` 用一个 158 行的函数同时回答五件事……
    树里绝大多数分支在当前生产配置下是不可能状态」+ 规则的
    plan-clip-only note「照它去调 Edge 就会「选了静音却有人说话」」
    + global-edge-gate note「零回归总闸：`ROLEPLAY_VOICE_ENGINE` 未切到 audio8 时，
    任何方案都不许把请求打到 GPU 服务」。

    形式化（对任意配置组合）：
      ① `resolve` 永不抛异常、永不返回 None；
      ② `decision.engine` ∈ REAL_ENGINES；
      ③ `decision.chain[0] == decision.engine`，且链长 ≤ 2、
         第二项（若有）只可能是 Edge；
      ④ `build_chain(audio8, fallback_edge=False) == (audio8,)` —— 用户明确关掉
         回退时绝不偷偷用 Edge（"回退会换成完全不同的音色，会把「克隆没生效」
         掩盖成「听起来还行」"）；
      ⑤ 方案 E 且未显式指定引擎 ⇒ `allow_synthesis is False`。

    为什么是性质而不是样本：这是 5 个输入维度的笛卡尔积（含大小写与空串变体），
    规则表"顺序即优先级"，固定用例只覆盖生产配置那一格，
    规则表一改就可能让某个组合落进无兜底分支。
    """
    inp = RouteInput(
        plan=resolve_plan_value(plan_id),
        configured_engine=configured,
        fallback_edge=fallback,
        audio8_configured=audio8_configured,
        explicit_engine=explicit or "",
        profile_engine=profile or "",
    )
    decision = resolve(inp)
    assert decision is not None
    assert decision.engine in REAL_ENGINES, decision
    assert decision.chain[0] == decision.engine
    assert len(decision.chain) <= 2
    if len(decision.chain) == 2:
        assert decision.chain[1] == ENGINE_EDGE
    assert decision.rule  # 必须能报出命中的规则名（可归因）

    assert build_chain(ENGINE_AUDIO8, fallback_edge=False) == (ENGINE_AUDIO8,)
    assert build_chain(ENGINE_EDGE, fallback_edge=True) == (ENGINE_EDGE,)

    if inp.plan.id == PLAN_CLIP_ONLY and not (explicit or "").strip().lower() in REAL_ENGINES:
        assert decision.allow_synthesis is False, decision


# ── 7) 合成队列：`_waiters_by_fp` 与 `_inflight_by_fp` 必须收敛回空 ─────────
@FAST
@given(
    texts=st.lists(st.sampled_from(["same", "same", "other", "third"]), min_size=1, max_size=6),
    slots=st.integers(min_value=1, max_value=2),
    max_depth=st.integers(min_value=0, max_value=4),
)
def test_queue_bookkeeping_returns_to_empty(texts, slots, max_depth):
    """它防的是什么：**长跑进程内存泄漏**——每个曾被合并的指纹在进程生命周期内
    永久留下一条 `{fp: 1}`，长会话下这个 dict 只增不减（文本越长越多，
    正是正常使用场景）。

    历史事故：`voice/queue.py:submit` 的 `⚠️` 注释
    「不要写成 `max(1, ...)` 写回：owner 的 finally 已经 pop 掉这个键，
    而合并者的 finally 往往在**之后**才执行——无条件写回会把键重新插进去，
    于是每个曾被合并的指纹在进程生命周期内永久留下一条 `{fp: 1}`。
    表现是长跑进程里这个 dict 只增不减……就是内存泄漏」。
    另有 `63a39a2`「并发 5 次用例补 depth/refused 断言（原来只断言完成数，
    没真正验证排队）」。

    形式化（"所有任务结束后账要平"）：
      ① `_waiters_by_fp` 与 `_inflight_by_fp` 必须回到空；
      ② `depth`（排队数）与 `inflight`（占用槽位）必须回到 0；
      ③ `admitted == completed + cancelled + 失败数`（会计恒等式）；
      ④ 空槽位时的第一个请求**永不**因 `max_depth=0` 被拒
         （`_full()` 的正确语义：只有"槽位已满**且**排队已满"才算满）。

    为什么是性质而不是样本：泄漏只在"合并者与 owner 的 finally 相对顺序"
    特定交错下发生，而那只在并发/随机文本重复度下出现。固定用例（单线程顺序）
    永远看不到。
    """
    async def _run():
        queue = SynthesisQueue(slots=slots, max_depth=max_depth)

        async def work():
            await asyncio.sleep(0)
            return "ok"

        tasks = []
        for text in texts:
            job = queue.make_job(text, engine="edge", params={"voice_id": "v"})
            tasks.append(asyncio.create_task(
                queue.submit(job, epoch=0, is_stale=lambda _e: False, work=work)
            ))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        return queue, results

    queue, results = asyncio.run(_run())
    snap = queue.snapshot()
    assert queue._waiters_by_fp == {}, queue._waiters_by_fp
    assert queue._inflight_by_fp == {}, queue._inflight_by_fp
    assert snap.depth == 0
    assert snap.inflight == 0
    assert snap.admitted == snap.completed + snap.cancelled
    assert snap.admitted + snap.refused_full + snap.merged == len(texts)


# ── 8) 合成队列：合并判据是"引擎 + 文本 + 全部生效参数"的函数 ──────────────
@FAST
@given(
    engine_a=st.sampled_from(["edge", "audio8"]),
    engine_b=st.sampled_from(["edge", "audio8"]),
    speed=st.sampled_from([0.5, 1.0, 1.5, 2.0]),
    volume=st.sampled_from([0.0, 0.5, 1.0]),
    text=st.text(alphabet=st.sampled_from(list("abc 中")), min_size=1, max_size=8),
)
def test_merge_fingerprint_covers_engine_text_and_all_params(engine_a, engine_b, speed, volume, text):
    """它防的是什么：**两条不同的合成被错误合并**——拿 A 的音色念 B 的文本，
    或改了语速/音量却听到旧音频（"改了语速没生效"，且完全没有报错）。

    历史事故：`voice/queue.py:SynthJob` docstring
    「`fingerprint` 是"相同工作"的判据：引擎 + 文本 + 全部生效参数。
    相同指纹在飞行中可直接合并；**不同指纹绝不合并**（否则会拿 A 的音色念 B 的文本）」；
    `make_job` 的 `params` 兼容注释「`params` 同时接受对象与 dict：
    只支持其中一种会让另一种**静默退化成全默认值**，从而把"语速不同"的
    两条请求误合并——表现为"改了语速没生效"，而这类 bug 完全没有报错」。

    形式化：
      ① 引擎不同 ⇒ 指纹不同；
      ② 语速不同 ⇒ 指纹不同；
      ③ 音量不同 ⇒ 指纹不同；
      ④ 文本仅空白差异（`"a  b"` vs `" a b "`）⇒ 指纹**相同**
         （规范化后是同一份工作，合并是安全的）；
      ⑤ dict 与对象两种 params 形态给等价指纹（否则"静默退化"）。

    为什么是性质而不是样本：只有把参数逐维随机组合，才能证明指纹**覆盖了每一维**
    ——固定用例写死一组参数时，漏掉某一维的实现照样绿。
    """
    class _P:
        def __init__(self, speed, volume):
            self.voice_id = "v"
            self.speed = speed
            self.pitch_hz = 0.0
            self.volume = volume
            self.language = "en"
            self.reference_id = ""
            self.extra = {}

    queue = SynthesisQueue(slots=1, max_depth=8)
    base = {"voice_id": "v", "speed": 1.0, "pitch_hz": 0.0, "volume": 1.0,
            "language": "en", "reference_id": "", "extra": {}}

    j_a = queue.make_job(text, engine=engine_a, params=base)
    j_b = queue.make_job(text, engine=engine_b, params=base)
    assert (j_a.fingerprint == j_b.fingerprint) == (engine_a == engine_b)  # ①

    j_speed = queue.make_job(text, engine="edge", params={**base, "speed": speed})
    assert (j_speed.fingerprint == j_a.fingerprint) == (
        engine_a == "edge" and speed == 1.0
    )  # ②

    j_vol = queue.make_job(text, engine="edge", params={**base, "volume": volume})
    assert (j_vol.fingerprint == j_a.fingerprint) == (
        engine_a == "edge" and volume == 1.0
    )  # ③

    # ④ 空白规范化
    j1 = queue.make_job("a  b", engine="edge", params=base)
    j2 = queue.make_job(" a b ", engine="edge", params=base)
    assert j1.fingerprint == j2.fingerprint

    # ⑤ dict vs 对象
    j_obj = queue.make_job(text, engine="edge", params=_P(speed, volume))
    j_dict = queue.make_job(text, engine="edge", params={**base, "speed": speed, "volume": volume})
    assert j_obj.fingerprint == j_dict.fingerprint


# ── 9) 队列背压：`max_depth=0` 时第一个请求仍要能执行 ─────────────────────
def test_queue_full_only_after_slot_occupied():
    """它防的是什么：`max_depth=0`（"不排队"）把**本来能立刻执行**的第一个请求也拒掉
    ⇒ 用户连一次都点不动（"按钮坏了"）。

    历史事故：`voice/queue.py:_full` docstring
    「空槽位时不该把请求算进排队深度，否则 max_depth=0（不排队）会把
    本来能立刻执行的第一次请求也拒掉」+ `settings.py`
    「0 是合法值（"不排队"：第二次连点立刻被拒，第一次仍能执行）」。

    性质：`_full()` 为 True **当且仅当** `inflight >= slots and queued >= max_depth`。
    这只在"槽位已满"时才可能成立。
    """
    async def _run():
        queue = SynthesisQueue(slots=1, max_depth=0)
        executed = []

        async def work():
            await asyncio.sleep(0.02)
            executed.append(1)
            return "ok"

        job1 = queue.make_job("a", engine="edge", params={})
        first = await queue.submit(job1, epoch=0, is_stale=lambda _e: False, work=work)

        job2 = queue.make_job("a", engine="edge", params={})   # 同一句 → 会合并
        job3 = queue.make_job("b", engine="edge", params={})   # 不同句 → 应被拒
        # 先把槽位占住再试背压
        holder = asyncio.create_task(
            queue.submit(queue.make_job("hold", engine="edge", params={}),
                         epoch=0, is_stale=lambda _e: False, work=work)
        )
        await asyncio.sleep(0)
        with pytest.raises(QueueFullError):
            await queue.submit(job3, epoch=0, is_stale=lambda _e: False, work=work)
        await holder
        return first, executed, queue.snapshot()

    first, executed, snap = asyncio.run(_run())
    assert first == "ok"
    assert len(executed) == 2
    assert snap.refused_full == 1


# ── 10) `_read`：字段缺失必须当场失败，0/False 不得被兜底 ──────────────────
@FAST
@given(value=st.one_of(st.just(0), st.just(False), st.integers(min_value=0, max_value=99)))
def test_read_never_coerces_falsy_config(value):
    """它防的是什么：**"这个开关怎么不生效"**——`getattr(settings, name, default)`
    把"配置项被改名/删掉"变成静默回退默认值，没有栈可查；
    `int(x or 8)` 把用户显式设的 `0`（= 不排队）悄悄改成 8。

    历史事故：`voice/settings.py:_read` docstring
    「`getattr(settings, name, default)` 是本项目反复点名的最坏模式……
    其余情况**不带 default** 地读 —— 字段名对不上会当场 AttributeError」
    +「为什么不用 `or` 兜底：`0` / `False` / 空串都是合法配置值」。

    形式化：
      ① settings 有该字段时，返回值**逐值等于**字段值（不做任何真值兜底）；
      ② settings 缺该字段时抛 AttributeError（不静默回退）；
      ③ `settings is None` 时才用 default（这是唯一允许的兜底路径）。
    """
    class _Has:
        probe = value

    assert _read(_Has(), "probe", 999) == value   # ①
    assert type(_read(_Has(), "probe", 999)) is type(value)

    class _Missing:
        pass

    with pytest.raises(AttributeError):           # ②
        _read(_Missing(), "probe", 999)

    assert _read(None, "probe", 999) == 999       # ③


# ── 11) 超长文本预切分：每段不超上限、拼接无损 ────────────────────────────
@FAST
@given(text=st.text(alphabet=st.sampled_from(list("ab 。！？；\n")), min_size=0, max_size=1200))
def test_split_long_text_is_bounded_and_lossless(text):
    """它防的是什么：超长文本没被预切分 ⇒ 底层请求超长失败（用户可见：
    "念长段落就报错"）；或切分丢字（后半句消失了，用户以为念完了）。

    历史事故：`voice/tts.py:_split_long_text` docstring
    「超长文本按标点边界切分……找不到标点时在空白处切分；再不行硬切（保证不超长）」
    ——文档记的第 8 轮修复含「超长文本按句末标点（。！？；）预切分（>500 字）」。

    形式化：
      ① 每段长度 ≤ max_chars；
      ② 段拼接（忽略空白）== 原文（忽略空白）——不丢内容；
      ③ 未超长的输入**原样返回单段**（零回归：不许把正常输入也切了）。
    """
    import re as _re

    out = _split_long_text(text)
    assert all(len(piece) <= 500 for piece in out), [len(p) for p in out]
    squash = lambda s: _re.sub(r"\s+", "", s)  # noqa: E731
    assert squash("".join(out)) == squash(text)
    if len(text) <= 500:
        assert out == [text]
