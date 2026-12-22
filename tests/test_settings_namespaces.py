"""配置域视图（core/settings/）的契约测试。

守什么（对应交付要求 a/b/c/d）：
    a) 每个视图能构造，且字段值与环境/源 Settings 逐字段一致；
    b) 视图里没有别的域的字段（拼写错、归属错都会红）；
    c) 218 个字段全部被至少一个视图覆盖（防搬运遗漏）；
    d) 15 个零读者字段有显式 deprecated 标注，且不多不少。

额外的两道闸（比交付要求更严，因为这两类错最贵）：
    e) 视图与 Settings 的**默认值 + 约束**（ge/le/gt/lt）逐字段一致 ——
       搬运时把 le=20000 抄成 le=2000 不会有人发现，只会有一天线上取值被拒；
    f) 原注释里的实测数据**逐字存在** —— 那些数字（"300 题 53.7%"）是项目里
       最贵的资产，搬进视图时掉一个字就等于删了六个月的实验记录。

设计说明：本文件刻意**不 import 生成器**，归属规则是独立重写的一份"规格"。
如果哪天有人改了视图的字段归属，这里会独立地失败，而不是跟着一起改。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from roleplay.config import Settings
from roleplay.core.settings import (
    DOMAIN_VIEWS,
    SettingsView,
)

REPO = Path(__file__).resolve().parent.parent
SETTINGS_PKG = REPO / "src/roleplay/core/settings"

#: config.py 里「本次新增的域视图说明块」的开头标记。
#: 用它把"新写的话"与"从原文件搬来的字段注释"分开——测试只对后者做逐字比对。
_VIEW_LAYER_SENTINEL = "══════════ 配置域视图（命名空间层"

# ─────────────────────────── 规格：域归属 ───────────────────────────
# 独立于生成器重写一遍。前缀规则 + 少量显式例外，理由见各域视图的 docstring。
_APP_FIELDS = {
    "app_name", "debug", "cors_origins", "static_no_cache", "rate_limit_per_minute",
    # 端点身份跨 5-11 个模块共享，因此不属于 llm 域（llm 只管"怎么生成"）
    "llm_provider", "llm_model", "llm_api_key", "llm_base_url",
}

# 一眼看不出归属、必须靠语义判断的字段：显式列出来，附归属理由。
_EXPLICIT = {
    # 归 llm：只影响"怎么生成"，不是端点身份
    "max_tokens_per_reply": "llm",   # 回复长度硬闸，本地端点上取代 cloud_max_tokens_per_reply
    "ollama_base_url": "llm",        # 嵌入/推理共用，但语义是"LLM 端点地址族"
    # 归 retrieval：语义都是"检索/语料/索引"，哪怕字段名不含上述前缀
    "chunk_size": "retrieval", "top_k": "retrieval",
    # 知识通道调度：kb_ 前缀不在既定命名规则里，显式登记
    "kb_channel_timeout": "retrieval",
    "kb_compendium_warmup": "retrieval",
    "embedder": "retrieval", "embed_model": "retrieval", "embed_dim": "retrieval",
    "knowledge_dir": "retrieval", "characters_dir": "retrieval",
    "chroma_persist_dir": "retrieval",
    "enable_web": "retrieval", "tavily_api_key": "retrieval",
    "ingest_allowed_roots": "retrieval", "allowed_ingest_hosts": "retrieval",
    "enable_url_ingest": "retrieval",
    # 归 memory：生命周期/画像，而非检索通道
    "event_extract_enabled": "memory", "enable_session_memory": "memory",
    # 归 conversation：一次对话"长什么样"
    "enable_emotion": "conversation", "enable_live2d": "conversation",
    "enable_dynamic_followups": "conversation", "enable_history_summary": "conversation",
    "history_summary_threshold": "conversation", "murmur_enabled": "conversation",
    "character_card_path": "conversation", "prompt_config_path": "conversation",
    "max_message_length": "conversation",
}

_PREFIXES = {
    "llm": ("llm_", "cloud_"),
    "retrieval": ("rag_", "plot_", "graph_", "compendium_", "web_"),
    "memory": ("memory_", "profile_", "longterm_", "session_memory_"),
    "conversation": ("emotion_", "live2d_", "repetition_guard_", "refine_"),
    # qq_voice_* 归语音（"何时出声、哪个音色"），qq_* 归渠道（"谁能说话"）
    "voice": ("voice_", "whisper_", "stt_", "tts_", "edge_tts_", "qq_voice_"),
    "channel": ("qq_",),
}


def expected_domain(field: str) -> str:
    """规格版归属判定：与 core/settings/ 下的实际归属必须一致。"""
    if field in _APP_FIELDS:
        return "app"
    if field in _EXPLICIT:
        return _EXPLICIT[field]
    for domain, prefixes in _PREFIXES.items():
        if field.startswith(prefixes):
            return domain
    raise AssertionError(
        f"{field} 在规格里没有归属——新增字段时请同步 core/settings/ 与本文件的 _EXPLICIT"
    )


#: 15 个「src 内零读者」字段（2026-11-14 AST 实测，与涉及面总图 §2.3 名单逐字一致）。
#: 分两档：前 8 个仍被 scripts/ 读（不能删），后 7 个才是真死配置。
SCRIPT_ONLY_DEAD = {
    "graph_cache_dir", "graph_extract_batch", "graph_extract_max_tokens",
    "graph_extract_timeout", "plot_cache_dir", "plot_extract_concurrency",
    "plot_extract_max_tokens", "plot_extract_timeout",
}
TRULY_DEAD = {
    "emotion_jina_model", "plot_semantic_rerank_enabled", "plot_semantic_rerank_min",
    "plot_semantic_rerank_top", "plot_semantic_zh_enabled", "tts_default_format",
    "voice_request_timeout",
}
ALL_DEAD = SCRIPT_ONLY_DEAD | TRULY_DEAD

#: Settings 字段总数的**当前**契约值。
#: 这个数字刻意写死：它是"有人往全局配置里偷偷加字段"的唯一闸门。
#: 变更史（每次变动都要在这里留一行，否则下一个人无从判断是笔误还是故意）：
#:   218  2026-11-14 域视图建立时的基线（涉及面总图 §2 实测）
#:   220  2026-11-14 语音域补口：+voice_queue_max_depth / +voice_segment_by_sentence
#:        —— 这两个开关原先只在 core/voice/settings.py 里 getattr 读、Settings 无字段，
#:        导致改 .env 完全无效（恒返回 8 / False）。补字段是修 bug，不是扩配置面。
#:   222  2026-11-14 通道调度：+kb_channel_timeout / +kb_compendium_warmup
#:        —— 通道超时原先硬编码 10.0s 不可配，实测 compendium 冷启动 3.16s 会被误判超时；
#:        预热开关把 3.16s 挪到启动期（实测降到 49ms）。两者都属检索域配置。
#:   224  2026-12-09 STT 语种可配：+whisper_language / +whisper_initial_prompt
#:        —— stt.py 里 language="zh" 与中文 initial_prompt 原先是**双写死**的，与
#:        voice_language="en" 默认配置矛盾。实测边缘英文音频（edge-tts 合成）返回
#:        "转写语音识别，译试证。这是一个运输的诗词。这些人都不认识"；把 language
#:        改为自动检测后 6 段中英样本全对。补字段是修 bug，不是扩配置面。
EXPECTED_FIELD_COUNT = 224


@pytest.fixture(scope="module")
def settings() -> Settings:
    """一份真实 Settings（conftest 已把所有外部依赖钉成离线值）。"""
    return Settings()


VIEWS = list(DOMAIN_VIEWS.values())


# ═══════════════ a) 每个视图能构造且字段值与环境一致 ═══════════════
def test_all_seven_views_exist():
    assert set(DOMAIN_VIEWS) == {
        "app", "llm", "retrieval", "memory", "conversation", "voice", "channel",
    }
    assert {v.domain for v in VIEWS} == set(DOMAIN_VIEWS)


def test_settings_property_matches_registry(settings):
    """Settings 上的 property 与 DOMAIN_VIEWS 必须一一对应，否则文档会漂。"""
    for key, cls in DOMAIN_VIEWS.items():
        view = getattr(settings, key)
        assert isinstance(view, cls), f"settings.{key} 应返回 {cls.__name__}"
        assert isinstance(view, SettingsView)


def test_view_values_equal_source_settings(settings):
    """视图与源 Settings 逐字段相等（全 218 个字段，一个不漏）。"""
    checked = 0
    for view in (getattr(settings, k) for k in DOMAIN_VIEWS):
        for name in view.field_names():
            assert getattr(view, name) == getattr(settings, name), (
                f"{type(view).__name__}.{name} 与 Settings.{name} 不一致"
            )
            checked += 1
    assert checked == len(Settings.model_fields)


# 每个域挑一个字段，用 monkeypatch 注入环境变量，验证「env → Settings → 视图」整条链通。
# 只挑每个域里最典型、且 conftest 没有钉死的字段。
_ENV_CASES = [
    ("app", "ROLEPLAY_APP_NAME", "app_name", "视图验证专用名字"),
    ("llm", "ROLEPLAY_LLM_TOP_P", "llm_top_p", "0.77"),
    ("retrieval", "ROLEPLAY_PLOT_FUSE_K", "plot_fuse_k", "7"),
    ("memory", "ROLEPLAY_MEMORY_RETENTION_DAYS", "memory_retention_days", "45"),
    ("conversation", "ROLEPLAY_REPETITION_GUARD_WINDOW", "repetition_guard_window", "5"),
    ("voice", "ROLEPLAY_VOICE_AUDIO8_MODEL", "voice_audio8_model", "probe-model"),
    ("channel", "ROLEPLAY_QQ_COMMAND_PREFIX", "qq_command_prefix", "/"),
]


@pytest.mark.parametrize("domain,env_name,field,raw", _ENV_CASES)
def test_view_reflects_environment(monkeypatch, domain, env_name, field, raw):
    """env 变量设成什么，对应视图字段就必须是什么（防视图绕过 env 走私默认值）。"""
    monkeypatch.setenv(env_name, raw)
    fresh = Settings()
    view = getattr(fresh, domain)
    expected = getattr(fresh, field)
    assert getattr(view, field) == expected
    # 再确认这个值确实来自 env 而不是恰好的默认值
    default = Settings.model_fields[field].default
    assert expected != default or str(expected) == raw


def test_views_are_frozen(settings):
    """视图必须不可变：它是配置快照，运行期被改写会让"配置只在启动解析一次"失效。"""
    with pytest.raises(Exception):
        settings.voice.voice_engine = "audio8"  # type: ignore[misc]


def test_view_slicing_is_not_cached_but_cheap(settings):
    """每次访问都是新切片（不往 frozen 实例里塞缓存），但值必须一直相等。"""
    a = settings.voice
    b = settings.voice
    assert a == b                      # frozen dataclass 值相等
    assert a is not b                  # 但不是同一个对象（无隐藏缓存状态）
    assert a.voice_engine == b.voice_engine


# ═══════════════ b) 视图里没有别的域的字段 ═══════════════
def test_no_cross_domain_fields():
    """每个视图的字段都必须按规格属于自己那一域（拼错前缀/搬错域都会红）。"""
    for view in VIEWS:
        for name in view.field_names():
            assert expected_domain(name) == view.domain, (
                f"{view.__name__ if hasattr(view, '__name__') else type(view).__name__}"
                f" 含不属于 {view.domain} 域的字段 {name}（规格判定：{expected_domain(name)}）"
            )


def test_views_are_disjoint():
    """一个字段只能属于一个域——两处都放等于两份真相。"""
    seen: dict[str, str] = {}
    for view in VIEWS:
        for name in view.field_names():
            assert name not in seen, (
                f"{name} 同时属于 {seen[name]} 与 {view.domain} 两个域视图"
            )
            seen[name] = view.domain


def test_no_view_declares_phantom_field(settings):
    """视图里不能有 Settings 上不存在的名字（from_settings 用裸 getattr，拼错必炸）。"""
    real = set(Settings.model_fields)
    for view in VIEWS:
        phantom = set(view.field_names()) - real
        assert not phantom, f"{view.domain} 视图含 Settings 上不存在的字段：{phantom}"


def test_from_settings_raises_on_phantom_field():
    """反向验证：给视图塞一个 Settings 没有的字段，from_settings 必须报错而不是静默。

    这条是本包最重要的性质：知识库里 74 处 `getattr(settings,"x",default)` 之所以危险，
    就在于"字段名写错"会静默变成"这个开关不生效"。视图切片用裸 getattr + 显式报错，
    把这类错误前移到测试期。
    """
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class BrokenView(SettingsView):
        domain = "broken"
        definitely_not_a_setting: str = "x"

    with pytest.raises(AttributeError, match="definitely_not_a_setting"):
        BrokenView.from_settings(Settings())


# ═══════════════ c) 218 个字段全部被覆盖 ═══════════════
def test_every_settings_field_is_covered():
    """防搬运遗漏：Settings 任一字段都必须落在某个视图里。"""
    covered: set[str] = set()
    for view in VIEWS:
        covered |= set(view.field_names())
    missing = set(Settings.model_fields) - covered
    assert not missing, f"以下字段没有被任何域视图覆盖：{sorted(missing)}"


def test_coverage_count_matches_source():
    """数量也要对得上，防止"覆盖了但多抄了不存在的东西"这类对冲错误。"""
    assert len(Settings.model_fields) == EXPECTED_FIELD_COUNT
    total = sum(len(v.field_names()) for v in VIEWS)
    assert total == EXPECTED_FIELD_COUNT


def test_field_ownership_matches_spec():
    """全量规格比对：每个 Settings 字段的实际归属 == 规格预期归属。"""
    actual = {name: v.domain for v in VIEWS for name in v.field_names()}
    mismatched = {
        name: (actual.get(name), expected_domain(name))
        for name in Settings.model_fields
        if actual.get(name) != expected_domain(name)
    }
    assert not mismatched, f"归属与规格不符（实际, 预期）：{mismatched}"


# ═══════════════ d) 15 个零读者字段有明确 deprecated 标注 ═══════════════
def test_dead_fields_are_marked_deprecated():
    """15 个零读者字段必须显式留痕——不然下一个人只会看到"没人用"就删掉。"""
    marked: dict[str, str] = {}
    for view in VIEWS:
        marked.update(view.deprecated_fields())
    assert set(marked) == ALL_DEAD, (
        f"deprecated 标注与实际零读者字段不符：多标 {set(marked) - ALL_DEAD}，"
        f"漏标 {ALL_DEAD - set(marked)}"
    )
    for name, reason in marked.items():
        assert reason.strip(), f"{name} 的 deprecated 说明为空，等于没标注"
        assert len(reason) >= 8, f"{name} 的 deprecated 说明太短，请写清后果：{reason!r}"


def test_deprecated_marks_distinguish_script_readers():
    """8 个"脚本还在读"的字段必须与 7 个"真死"字段给出**不同**的说明。

    混为一谈的代价很具体：涉及面总图 §2.3 把这 15 个笼统列为"死配置"，
    照那份名单删掉就会打挂 scripts/build_graph.py 与 build_plot_graph.py。
    """
    marked: dict[str, str] = {}
    for view in VIEWS:
        marked.update(view.deprecated_fields())
    for name in SCRIPT_ONLY_DEAD:
        assert "scripts" in marked[name], (
            f"{name} 仍被 scripts/ 读取，说明里必须点明，否则会被当成真死配置删掉"
        )
    for name in TRULY_DEAD:
        assert name in marked


def test_live_fields_not_marked_deprecated():
    """反向：活的字段不能被误标 deprecated（那会诱导别人删掉在用配置）。"""
    marked: set[str] = set()
    for view in VIEWS:
        marked |= set(view.deprecated_fields())
    # 这几个字段虽在 AST 扫描里显示"src 内 0 读者"，但它们是活的：
    # llm_profile_for() 间接读取，属于方法体内属性访问，扫描器不计。
    for live in ("llm_temperature", "llm_top_p", "llm_repetition_penalty",
                 "cloud_max_tokens_per_reply", "max_tokens_per_reply",
                 "cloud_llm_top_p", "cloud_llm_temperature"):
        assert live not in marked, f"{live} 是被 llm_profile_for 间接读取的活配置，不能标死"


# ═══════════════ e) 默认值与约束逐字段一致 ═══════════════
def _constraints(metadata) -> dict[str, float]:
    """视图侧约束：setting_field 把裸值存在 metadata 键上。"""
    return {
        name: metadata[name]
        for name in ("ge", "le", "gt", "lt")
        if name in metadata
    }


def _src_constraints(field_name: str) -> dict[str, float]:
    """从 pydantic FieldInfo 里抽 ge/le/gt/lt（对象形如 Ge(ge=50)）。"""
    out: dict[str, float] = {}
    for m in Settings.model_fields[field_name].metadata:
        for name in ("ge", "le", "gt", "lt"):
            value = getattr(m, name, None)
            if value is not None:
                out[name] = value
    return out


def _iter_view_fields():
    """遍历视图的真实设置字段（跳过 ClassVar 的 domain 等非字段属性）。"""
    from dataclasses import fields as dc_fields

    for view in VIEWS:
        for f in dc_fields(view):
            yield view, f


def test_view_defaults_match_settings():
    """视图默认值必须等于 Settings 默认值——这是"搬运"而非"重新设计"的证据。"""
    bad = []
    for view, f in _iter_view_fields():
        src = Settings.model_fields[f.name]
        if f.default != src.default:
            bad.append((view.domain, f.name, f.default, src.default))
    assert not bad, f"默认值与 Settings 不一致（域, 字段, 视图, 源）：{bad}"


def test_view_constraints_match_settings():
    """视图记录的 ge/le/gt/lt 必须与 Settings 声明的完全一致。

    这条比默认值更重要：约束抄错不会立刻报错，只会在某天有人设一个合法值时被拒。
    """
    bad = []
    for view, f in _iter_view_fields():
        view_c = _constraints(f.metadata)
        src_c = _src_constraints(f.name)
        if view_c != src_c:
            bad.append((view.domain, f.name, view_c, src_c))
    assert not bad, f"约束与 Settings 不一致（域, 字段, 视图, 源）：{bad}"


    def test_voice_settings_name_is_not_shadowed_by_config_view(self):
        """`settings.voice` 是**扁平视图**，`core.voice.settings.VoiceSettings` 是**域快照**。

        两者同名但是不同的东西：前者 1:1 镜像 Settings 字段（供域视图/测试用），
        后者是语音域内部组装后的不可变快照（含嵌套 Audio8Settings / VoiceLimits）。
        混淆的后果很具体：以为写了 `settings.voice.segment_by_sentence` 就改了域行为，
        实际域读的是 `VoiceSettings.from_settings(...).segment_by_sentence`。
        这条把两者的接缝钉住——域快照的这两个值必须逐字来自扁平配置。
        """
        from roleplay.core.voice.settings import VoiceSettings as VoiceDomainSettings

        s = Settings()
        flat = s.voice          # core/settings/ 的切片视图
        domain = VoiceDomainSettings.from_settings(s)  # 语音域自己的快照
        assert domain.limits.queue_max_depth == flat.voice_queue_max_depth
        assert domain.segment_by_sentence == flat.voice_segment_by_sentence


# ═══════════════ 语音域两个开关：env 必须真的能改到域行为 ═══════════════
# 背景：这两个字段原先**不存在**于 Settings，域内用 `getattr(s, name, default)` 读，
# 于是 `getattr` 恒返回默认值 8 / False ——「看起来可配、实际不可配」。
# 这类 bug 极隐蔽：配置项在文档里、在 .env 里都写得出，就是不生效，且没有任何报错。
# 因此下面三条不只验构造参数，而是验**整条链**：env → Settings → 域快照 → 消费者。
@pytest.mark.parametrize(
    "env_name,raw,expect_flat,expect_domain",
    [
        ("ROLEPLAY_VOICE_QUEUE_MAX_DEPTH", "3", 3, 3),
        # 0 是合法值（"不排队"）：若实现写成 `int(x or 8)`，这里会红成 8
        ("ROLEPLAY_VOICE_QUEUE_MAX_DEPTH", "0", 0, 0),
        ("ROLEPLAY_VOICE_SEGMENT_BY_SENTENCE", "true", True, True),
        ("ROLEPLAY_VOICE_SEGMENT_BY_SENTENCE", "false", False, False),
    ],
)
def test_voice_switch_env_reaches_domain_snapshot(
    monkeypatch, env_name, raw, expect_flat, expect_domain
):
    """设 .env 后 `get_settings().voice` 能读到新值 —— 不只是构造参数生效。"""
    from roleplay.config import get_settings
    from roleplay.core.voice.settings import VoiceSettings as VoiceDomainSettings

    monkeypatch.setenv(env_name, raw)
    get_settings.cache_clear()
    try:
        s = get_settings()  # 走真实 env 解析路径（不是手工 Settings(**kwargs)）
        assert getattr(s, env_name.removeprefix("ROLEPLAY_").lower()) == expect_flat
        assert getattr(s.voice, env_name.removeprefix("ROLEPLAY_").lower()) == expect_flat
        domain = VoiceDomainSettings.from_settings(s)
    finally:
        get_settings.cache_clear()

    if "QUEUE_MAX_DEPTH" in env_name:
        assert domain.limits.queue_max_depth == expect_domain
    else:
        assert domain.segment_by_sentence == expect_domain


def test_voice_switch_env_reaches_synthesis_queue(monkeypatch):
    """端到端：env 里的排队深度必须真的变成 `SynthesisQueue.max_depth`。

    只验到域快照还不够——快照对而消费者没接上，用户看到的仍是旧行为
    （`max_depth` 决定背压阈值，写错等于 429 永远不触发或一上来就触发）。
    """
    from roleplay.config import Settings as _S
    from roleplay.core.voice.service import VoiceService

    monkeypatch.setenv("ROLEPLAY_VOICE_QUEUE_MAX_DEPTH", "3")
    monkeypatch.setenv("ROLEPLAY_VOICE_DATA_DIR", str(_tmp_voice_dir()))
    svc = VoiceService(_S())
    assert svc.queue.max_depth == 3


def test_voice_switches_reject_out_of_range():
    """约束必须真生效：排队深度 <0 或 >64 应被 pydantic 拒（防手滑把内存当队列）。"""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(voice_queue_max_depth=-1)
    with pytest.raises(ValidationError):
        Settings(voice_queue_max_depth=65)


def _tmp_voice_dir():
    import tempfile
    from pathlib import Path

    return Path(tempfile.mkdtemp(prefix="voice_sw_"))


# ═══════════════ 原注释里的实测数据逐字存在 ═══════════════
# 抽的是 config.py 里最贵的几段实测结论。它们搬丢一个字，等于删掉当时的实验记录。
_PRICED_COMMENTS = [
    # top_k：检索无判别力的实测（0.702 vs 0.695）
    "实测相关/无关两组原始余弦完全重叠",
    # 剧情注入预算：300 题注入口径三档实测
    "300 题**注入口径**实测",
    "1000 字符 → 37.3%｜2400 → 49.7%｜3200 → 55.0%",
    # PPR 迭代上限：20 与 40 轮质量完全相同、p95 178ms
    "300 题实测 20 与 40 轮**质量完全相同**",
    # RRF k：k=60 时通道权重压过名次
    "k=60 时边证据霸占全部名额",
    # 别名可信度：2949 个中文正名里 1820 个零命中
    "2949 个中文正名实体里 1820 个（62%）的中文名零命中",
    # 语义通道：bge-m3 换模型 +9.6pt
    "300 题 严格通过 53.7% → **63.3%（+9.6pt）**",
    # 候选配额：3/6 vs 5/10 消融
    "5/10 → 严格 **53.7%**",
    # 补位重排 keep=5 在独立复核集上非负
    "keep=5：300 题 **+4**，全新 200 题 **+1**",
    # 会话历史字符预算：mock 自我复制炸到 7.77 亿字符
    "52 轮会话涨到 7.77 亿字符",
    # Audio8 单并发：6GB 显存实测
    "RTX 4050 Laptop 实测 6141MiB",
    # 复读抑制：模型逐字复现 mes_example
    "模型会把 mes_example 示范句逐字复现",
    # QQ 语音上限：切片库最长 62.6s
    "切片库实测最长 62.6s",
]


@pytest.mark.parametrize("fragment", _PRICED_COMMENTS)
def test_priced_comments_survived_the_move(fragment):
    """每条实测结论都必须能在 core/settings/ 下找到原文。"""
    hits = [
        p.name for p in SETTINGS_PKG.glob("*.py")
        if fragment in p.read_text(encoding="utf-8")
    ]
    assert hits, f"实测注释在搬运中丢失：{fragment!r}"


def test_no_comment_bulk_lost():
    """原 Settings 类体的**每一条字段注释**都必须在视图里原样出现。

    为什么这条比数量统计更严：注释是"这段配置为什么取这个值"的唯一载体，
    丢一行就等于删掉一次实验记录。这里做逐行集合比对，不做计数近似。

    排除掉本次新增的域视图说明块（它以 _VIEW_LAYER_SENTINEL 开头）——
    那段是新写的，不是从 config.py 搬来的。
    """
    def comment_lines(text: str) -> list[str]:
        return [
            ln.strip() for ln in text.splitlines()
            if ln.strip().startswith("#") and ln.strip() != "#"
        ]

    src = (REPO / "src/roleplay/config.py").read_text(encoding="utf-8")
    body = src[src.index("class Settings(BaseSettings):"):]
    original_only = body.split(_VIEW_LAYER_SENTINEL)[0]
    assert _VIEW_LAYER_SENTINEL.strip() in body, (
        "config.py 里找不到域视图说明块的判定标记，本测试的分界失效"
    )

    in_views = set()
    for p in SETTINGS_PKG.glob("*_settings.py"):
        in_views |= set(comment_lines(p.read_text(encoding="utf-8")))

    lost = [ln for ln in comment_lines(original_only) if ln not in in_views]
    assert not lost, "以下注释在搬运中丢失（逐字比对）：\n" + "\n".join(lost)


# ═══════════════ 硬约束：不改 env 契约、新代码无带默认值的 getattr ═══════════════
def test_env_prefix_and_settings_shape_unchanged(settings):
    """ROLEPLAY_ 前缀与 frozen 语义是 72 个脚本依赖的契约，视图层不得动摇。"""
    assert Settings.model_config["env_prefix"] == "ROLEPLAY_"
    assert Settings.model_config["frozen"] is True
    assert Settings.model_config["extra"] == "ignore"
    # 老访问路径必须照旧
    assert isinstance(settings.debug, bool)


def test_get_settings_is_still_a_cached_singleton():
    """get_settings() 的返回类型与缓存语义未变（25 个模块 + 72 个脚本靠它）。"""
    from roleplay.config import get_settings

    get_settings.cache_clear()
    a = get_settings()
    b = get_settings()
    assert a is b
    assert isinstance(a, Settings)
    get_settings.cache_clear()


def test_no_getattr_with_default_in_new_code():
    """新代码里 `getattr(settings, "xxx", default)` 必须为 0 处。

    这个模式会让拼写错误在运行期变成"开关不生效"而没有栈——
    知识库里已经踩过 74 次，别再往配置层加。

    用 AST 而不是正则：正则会把文档字符串里"讲解这个反模式"的引用也算违规
    （本包 base.py 正好在注释里引用了它）。
    """
    import ast

    offenders = []
    for path in sorted(SETTINGS_PKG.glob("*.py")) + [REPO / "src/roleplay/config.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Name) and func.id == "getattr"):
                continue
            if len(node.args) < 3:
                continue  # 无默认值 → 拼错会抛异常，是安全写法
            target, name = node.args[0], node.args[1]
            if not (isinstance(target, ast.Name) and target.id in {"settings", "s"}):
                continue
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                offenders.append(f"{path.name}:{node.lineno}: getattr({target.id}, {name.value!r}, ...)")
    assert not offenders, "配置层出现带默认值的 getattr：\n" + "\n".join(offenders)


def test_settings_module_does_not_import_core_settings_eagerly():
    """config.py 不能在模块级 import core.settings。

    否则 root 层的 config 会静态依赖 core 层，而 config 是依赖图里最底那一层
    （25 个模块 + 72 个脚本的最早 import 入口）。视图属性内部延迟 import 才是对的。
    """
    import ast

    tree = ast.parse((REPO / "src/roleplay/config.py").read_text(encoding="utf-8"))
    module_level = [
        n for n in tree.body
        if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    for node in module_level:
        names = (
            [a.name for a in node.names] if isinstance(node, ast.Import)
            else [node.module or ""]
        )
        for name in names:
            assert "core.settings" not in (name or ""), (
                f"config.py 模块级 import 了 {name}——必须改成属性内延迟 import"
            )
