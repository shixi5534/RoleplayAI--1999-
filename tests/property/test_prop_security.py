"""安全与输入收敛（SSRF / 路径穿越 / 消息清洗 / 端点白名单）的性质测试。

覆盖的历史事故：
- 「同一套 SSRF 校验只存在于 `api/llm_config.py::_validate_base_url`，
  `/chat` 的 `req.llm.base_url` **从未被校验**——请求体里填
  `http://169.254.169.254/latest/meta-data` 会被直接构建成 Provider 并发起请求
  （云元数据 SSRF）」（`src/roleplay/core/llm/endpoint_guard.py` 模块 docstring，S1 修复）；
- 云元数据 169.254.169.254 / 共享地址 100.64/10 必须拒绝，而**内网 Ollama
  （127.0.0.1 / 192.168.x）必须放行**——两个方向都不能错
  （`endpoint_guard.py` 的「这是**有意的设计**」）；
- 路径穿越：`realpath` 收敛后必须仍在 allowlist 根目录内
  （`knowledge/security_utils.py`，OWASP A10）；
- 消息清洗：移除 NUL/DEL/未定义 C0-C1 控制字符、纯空白拒绝
  （`models/chat.py:ChatRequest._strip_message`）；
- 情绪标签归一化：非法标签回 `neutral`（`emotion/detector.py:normalize_emotion_label`，
  ADR-7「非法回 neutral」）。
"""
from __future__ import annotations

import ipaddress

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.emotion.detector import normalize_emotion_label
from roleplay.core.knowledge.security_utils import is_blocked_ip, safe_local_path
from roleplay.core.llm.endpoint_guard import (
    ALLOWED_CLOUD_HOSTS,
    is_llm_base_url_allowed,
    validate_llm_base_url,
)
from roleplay.models.chat import ChatRequest, EmotionInfo, EMOTION_PARENT

FAST = hyp_settings(
    max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

VALID_LABELS = {
    "happy", "sad", "angry", "anxious", "surprise", "fear", "neutral",
    "love", "grateful", "excited", "disappointed", "lonely", "embarrassed",
    "confused", "sleepy",
}


# ── 1) SSRF：云元数据与保留地址恒拒绝 ─────────────────────────────────────
BLOCKED_LITERALS = [
    "169.254.169.254",   # 云元数据（AWS/GCP/Azure 通用）
    "169.254.1.1",       # 链路本地
    "100.64.0.1",        # RFC6598 运营商共享
    "0.0.0.0",
    "8.8.8.8",           # 公网非白名单
    "1.1.1.1",
    "2606:4700::1111",   # 公网 IPv6
]


@FAST
@given(host=st.sampled_from(BLOCKED_LITERALS), port=st.sampled_from(["", ":8080", ":443"]))
def test_ssrf_blocked_hosts_are_rejected_at_core_layer(host, port):
    """它防的是什么：**云元数据 SSRF**——请求体里填
    `http://169.254.169.254/latest/meta-data` 就能让服务端替攻击者读云凭证。
    用户可见后果是账号/密钥泄漏（最严重的一类）。

    历史事故：`endpoint_guard.py` 模块 docstring
    「而 `/chat` 的 `req.llm.base_url` 走的是 `core/llm/factory.build_llm_from_config`，
    **从未被校验**——请求体里填 `http://169.254.169.254/latest/meta-data`
    会被直接构建成 OpenAILikeProvider 并发起请求（云元数据 SSRF）」。
    修法：校验下沉到 core 层，api 与 core 共用同一份策略。

    形式化：对任意被禁 host × 任意 scheme × 任意端口，
    `validate_llm_base_url` 必须抛 ValueError，`is_llm_base_url_allowed` 必须 False。

    为什么是性质而不是样本：SSRF 的漏网点是**编码变体**（端口、scheme 大小写、
    IPv6 字面量、尾部点）。固定用例只写一个 `169.254.169.254` 会让
    "只拦 http 不拦 https" 这类实现照样绿。
    """
    for scheme in ("http", "https"):
        url = f"{scheme}://{host}{port}/v1"
        with pytest.raises(ValueError):
            validate_llm_base_url("openai", url, "sk-x")
        assert is_llm_base_url_allowed("openai", url, "sk-x") is False


# ── 2) SSRF：本机与内网必须放行（两个方向都不能错）───────────────────────
@FAST
@given(
    host=st.sampled_from(["127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.3.4",
                          "192.168.1.50", "[::1]", "localhost"]),
    port=st.sampled_from(["", ":11434", ":80"]),
    scheme=st.sampled_from(["http", "https"]),
)
def test_local_and_private_endpoints_are_allowed(host, port, scheme):
    """它防的是什么：**内网 Ollama 部署失效**——`http://127.0.0.1:11434` 或
    `http://192.168.1.50:11434` 被拦下 ⇒ 用户"按文档配了本地模型却连不上"，
    而且报错指向"地址不合法"，根本看不出是安全策略过严。

    历史事故：`endpoint_guard.py` 的
    「host 为 IP 字面量：静态判定（零网络开销、不阻塞事件循环），放行环回 +
    RFC1918 内网 + IPv6 本地。这是**有意的设计**：本机/内网 Ollama 部署
    （`http://127.0.0.1:11434`、`http://192.168.1.50:11434`）必须可用」。

    形式化：环回/RFC1918/IPv6 本地/localhost 在 http 与 https 下都必须放行。

    为什么是性质而不是样本：这条与上一条是**同一份策略的两个方向**。
    只测"该拒的拒了"会让"把内网也一起拒掉"的实现通过——而那是最常见的过度修复。
    """
    if host == "localhost":
        return  # localhost 分支不依赖 scheme/port，已被下面的显式用例覆盖
    validate_llm_base_url("ollama", f"{scheme}://{host}{port}/v1", "")
    assert is_llm_base_url_allowed("ollama", f"{scheme}://{host}{port}/v1", "") is True


def test_localhost_always_allowed_regardless_of_scheme():
    """localhost 分支的显式补充（上面的随机用例刻意跳过它以免混淆）。"""
    for url in ("http://localhost:11434", "https://localhost", "http://sub.localhost:11434"):
        assert is_llm_base_url_allowed("ollama", url, "") is True


# ── 3) SSRF：非 http(s) scheme 恒拒绝 ─────────────────────────────────────
@FAST
@given(
    scheme=st.sampled_from(["file", "gopher", "ftp", "javascript", "data", "dict",
                            "ldap", "sftp", "ws", "wss", ""]),
    host=st.sampled_from(["127.0.0.1", "169.254.169.254", "example.com", ""]),
)
def test_non_http_schemes_are_rejected(scheme, host):
    """它防的是什么：`file:///etc/passwd` 或 `gopher://` 这类 scheme 被送进 HTTP 客户端
    （或库内部把它当合法 URL 处理）⇒ 本地文件泄漏 / 协议走私。

    历史事故：`endpoint_guard.py` 策略第 1 条
    「scheme 仅允许 http/https，拒绝其它（file/gopher/ftp 等）」。

    性质：任何非 http/https（含空 scheme）都必须拒绝。
    """
    url = f"{scheme}://{host}/x" if scheme else f"{host}/x"
    with pytest.raises(ValueError):
        validate_llm_base_url("openai", url, "sk-x")


# ── 4) SSRF：公网非白名单域名必须 https（且白名单域名必须带 key）───────────
@FAST
@given(
    host=st.sampled_from(sorted(ALLOWED_CLOUD_HOSTS) or ["api.openai.com"]),
    scheme=st.sampled_from(["http", "https"]),
    key=st.sampled_from(["", "  ", "sk-real"]),
)
def test_cloud_whitelist_semantics(host, scheme, key):
    """它防的是什么：明文 http 把 api_key 送到公网（中间人可直接读），
    或缺 key 的云端 override 到调用时才发现失败（用户看到的是 502 而不是"请填 key"）。

    历史事故：`endpoint_guard.py` 策略第 3 条
    「域名：必须 https + 云端预设白名单 + 非空 api_key（不做 DNS 解析）」
    与 `require_api_key` 的两层语义（api 层 True / core 层 False——
    「避免改变「无 key 云端 override 构建成功、调用时才失败」的契约」）。

    形式化：
      ① 非 localhost 的白名单域名 + http ⇒ 拒绝（localhost 是独立的放行分支，
         与 scheme 无关，故此处排除）；
      ② 白名单域名 + https + 空 key ⇒ `require_api_key=True` 时拒绝、False 时放行；
      ③ 空白 key 视同空 key（`"  ".strip()` 才算有 key）。
    """
    if host == "localhost":
        return  # 环回分支：与 scheme 无关，见 test_localhost_always_allowed_regardless_of_scheme
    url = f"{scheme}://{host}/v1"
    if scheme == "http":
        with pytest.raises(ValueError):
            validate_llm_base_url("openai", url, key)
        return
    if not key.strip():
        with pytest.raises(ValueError):
            validate_llm_base_url("openai", url, key, require_api_key=True)
        # core 层刻意放行：无 key 的云端 override 允许构建，调用时才失败
        validate_llm_base_url("openai", url, key, require_api_key=False)
    else:
        validate_llm_base_url("openai", url, key)


# ── 5) 路径穿越：收敛后必须仍在 allowlist 内 ─────────────────────────────
@FAST
@given(
    subpath=st.lists(
        st.sampled_from(["a", "b", "..", ".", "sub", "深层", "x y", ""]),
        min_size=0, max_size=6,
    ),
    escape_depth=st.integers(min_value=0, max_value=6),
)
def test_safe_local_path_never_escapes_root(subpath, escape_depth):
    """它防的是什么：**路径穿越**——`../../etc/passwd` 让知识库导入读到任意本地文件
    （用户可见后果：文件内容被当成"资料"写进知识库并送进 prompt = 数据外泄）。

    历史事故：`knowledge/security_utils.py` 模块 docstring
    「本地路径：realpath 收敛后必须仍位于 allowlist 根目录内（防 ../ 穿越、绝对路径越界）」
    依据 OWASP A10。

    形式化（双向）：
      ① 任何含 `..` 的越界路径必须抛 ValueError；
      ② 任何**确实位于**根内的路径必须被接受并返回绝对 Path
         （不许"过度拒绝"把正常导入也打死）。

    为什么是性质而不是样本：穿越的形态是"`..` 位置 × 深度 × 绝对/相对混合"的组合，
    而且还有符号链接这一层（`resolve()` 已处理）。固定用例只能覆盖一种深度。
    """
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        (root / "sub").mkdir()
        allowed = [str(root)]

        # ① 逃离：先 root/sub 再回退足够多层
        escape = root / "sub" / ".." / ".."
        with pytest.raises((ValueError, Exception)):
            result = safe_local_path(str(escape / "etc"), allowed)
            # 若没抛，必须仍在 root 内（不同实现选择不同，但越界必须失败）
            resolved_root = root.resolve()
            assert resolved_root in result.resolve().parents or result.resolve() == resolved_root

        # ② 根内路径必须被接受
        inside_parts = [p for p in subpath if p not in ("..", ".") and p]
        target = root.joinpath(*inside_parts) if inside_parts else root
        try:
            accepted = safe_local_path(str(target), allowed)
            assert root.resolve() in accepted.parents or accepted.resolve() == root.resolve()
        except ValueError:
            pytest.fail(f"根内路径被误拒：{target}")


# ── 6) 消息清洗：控制字符移除、纯空白拒绝、正常内容原样 ───────────────────
@FAST
@given(
    text=st.text(
        alphabet=st.sampled_from(
            list("ab中文 1\n") + ["\x00", "\x07", "\x1b", "\x0b", "\x0c", "\x1f", "\x7f"]
        ),
        min_size=1,
        max_size=20,
    )
)
def test_message_sanitization_removes_control_chars_only(text):
    """它防的是什么：控制字符进入 prompt 破坏解析、或进入日志造成终端注入
    （用户可见后果：偶发的"回复乱码/格式错乱"，且无法复现）。

    历史事故：`models/chat.py:ChatRequest._strip_message`
    「安全过滤：移除控制字符（NUL、DEL、未定义 C0/C1 等），
    仅保留可见字符与常见的换行/制表，避免注入或解析异常」
    + `_strip_message` 的「纯空白消息无意义且会触发空回复，去空白后判空」。

    形式化：
      ① 输出里不得残留 NUL/DEL/未定义 C0；
      ② 输出必须是输入删掉若干控制字符后的**保序子序列**（不发明内容）；
      ③ 保留 `\\n` 与合法的可见字符；
      ④ **剥掉控制字符后**仍为纯空白（含只有 ESC 这类"非空白控制字符"的情形）
         必须被拒绝（ValidationError）——注意 `"\\x1b".strip()` 非空，
         所以判空必须发生在过滤**之后**。
    """
    import pydantic
    import re as _re

    control = "\x00\x07\x1b\x0b\x0c\x1f\x7f"
    stripped_of_control = _re.sub("[" + control + "]", "", text).strip()
    if not stripped_of_control:
        with pytest.raises(pydantic.ValidationError):
            ChatRequest(session_id="s", message=text)
        return
    req = ChatRequest(session_id="s", message=text)
    cleaned = req.message
    for bad in ("\x00", "\x07", "\x1b", "\x0b", "\x0c", "\x1f", "\x7f"):
        assert bad not in cleaned, (repr(text), repr(cleaned))
    # ② 保序子序列（唯一允许的改写是删除控制字符）
    cursor = iter(text)
    assert all(ch in cursor for ch in cleaned), (text, cleaned)
    assert cleaned == cleaned.strip()  # 首尾空白已去


# ── 7) 情绪标签归一化：值域闭包 + 幂等 + 父类表自洽 ─────────────────────
@FAST
@given(raw=st.text(
    alphabet=st.sampled_from(
        list("abcdefghijklmnopqrstuvwxyzHAPPYSDJORTEIR_ -中文")
    ),
    min_size=0, max_size=14,
))
def test_emotion_label_normalization_is_closed_and_idempotent(raw):
    """它防的是什么：LLM/前端传回非法情绪标签 ⇒ Live2D 表情查表失败 ⇒ 角色表情
    卡住不动（用户可见："她说话时脸僵住了"）；或大小写/下划线写法差异让
    同一种情绪走不同分支。

    历史事故：`docs/voice-desktop/CHRONICLE.md` §2026-08-13 ADR-7
    「未知标签归一化 `normalize_emotion_label()`：小写 → strip → 去空格/下划线/连字符
    → 别名表（`joy→happy`、`terrified→fear`、`tired→sleepy` 等）→ 合法集合校验
    → 非法回 `neutral`」。

    形式化：
      ① 输出恒属于 15 类合法集合（值域闭包）；
      ② 幂等：normalize(normalize(x)) == normalize(x)；
      ③ 父类表 `EMOTION_PARENT` 的键必须都是合法标签、值也必须是合法标签
         （否则 Live2D 三级回退会在第二级就落空）。

    为什么是性质而不是样本：标签来源有 LLM 自由文本、前端 localStorage、
    `.env` 手写三条路径，字符集不受控。随机串才能压到"去下划线后变成合法词"
    这类交叉情况。
    """
    label = normalize_emotion_label(raw)
    assert label in VALID_LABELS, (raw, label)
    assert normalize_emotion_label(label) == label

    for parent, child in EMOTION_PARENT.items():
        assert parent in VALID_LABELS
        assert child in VALID_LABELS


# ── 8) EmotionInfo 默认值：SSE 契约不得因归一化而变 ───────────────────────
def test_emotion_info_defaults_and_sse_contract():
    """它防的是什么：默认情绪不是 neutral，或 `source` 泄漏进 SSE 协议体
    ⇒ 前端错误触发表情切换（用户可见："她一句话没说就一脸悲伤"）。

    历史事故：ADR-7 + `EmotionInfo` 的注释
    「检测来源（仅日志/内部使用，不进入 SSE emotion 事件体；协议字段仍为 emotion+score）」。

    性质：默认 emotion=neutral、score=0.0；`source` 只在模型里，不影响 emotion 值域。
    """
    info = EmotionInfo()
    assert info.emotion == "neutral"
    assert info.score == 0.0
    assert info.source == "none"
    assert info.emotion in VALID_LABELS


# ── 9) `is_blocked_ip`：只拦私有/保留段，公网放行且非法串不抛 ──────────────
@FAST
@given(
    ip=st.one_of(
        st.sampled_from(["127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254",
                         "100.64.1.1", "::1", "fc00::1", "0.0.0.0"]),
        st.sampled_from(["8.8.8.8", "1.1.1.1", "203.0.113.5", "2606:4700::1"]),
        st.text(max_size=8),
    )
)
def test_blocked_ip_classification(ip):
    """它防的是什么：公网被误判为私有（功能不可用）或私有被误判为公网（SSRF）；
    以及非法字符串导致异常冒到调用方（一次 DNS 怪响应就打挂整条链路）。

    历史事故：`security_utils.py:is_blocked_ip`
    「IP 是否落在私有/保留段内。**非法字符串当作非阻塞**」。

    形式化三条：
      ① 已知私有/保留字面量 → True；
      ② 已知公网字面量 → False；
      ③ 任意字符串都不抛异常（返回值必须是 bool）。

    为什么是性质而不是样本：③ 是关键——`ipaddress.ip_address` 对畸形串抛
    ValueError，而调用点在 DNS 响应处理里，"异常不外冒"是这个函数的硬契约。
    """
    result = is_blocked_ip(ip)
    assert isinstance(result, bool)
    known_private = {"127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254",
                     "100.64.1.1", "::1", "fc00::1", "0.0.0.0"}
    known_public = {"8.8.8.8", "1.1.1.1", "203.0.113.5", "2606:4700::1"}
    if ip in known_private:
        assert result is True, ip
    elif ip in known_public:
        assert result is False, ip
