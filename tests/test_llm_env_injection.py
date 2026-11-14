"""LLM 配置 .env 注入防护回归测试（2026-10-15，对抗性审计 N1）。

背景：`/api/llm/switch` 的 model/base_url/api_key 原先只经 `.strip()` 处理，
`_persist_llm_env` 把值原样拼成 `KEY=VALUE` 行写入 .env。值内嵌 `\n` 可注入
额外环境变量行（如 `ROLEPLAY_LLM_BASE_URL=http://attacker/v1`），叠加
llm_switch 里的 `get_settings.cache_clear()` 即时生效、重启后持久化——
后续 LLM 请求会连真实 api_key 一并打向攻击者端点（凭据外泄）。
对抗性审查已在系统临时目录实证复现该攻击链。

补丁（双保险）：
- llm_switch 端点层对 model/base_url/api_key 快速失败（HTTP 400）；
- _persist_llm_env 写入点兜底拒绝（任何调用方都堵得住）。

约定（与 test_llm_key_persist.py 一致）：
- monkeypatch.chdir(tmp_path) 隔离 .env，绝不碰真实配置；
- 摘除 ROLEPLAY_LLM_* 环境变量，让 .env 成为唯一来源；
- 全程零网络：只做文件读写与状态码断言，不调用任何模型接口。
"""
import pytest
from fastapi.testclient import TestClient

from roleplay.api.llm_config import _persist_llm_env
from roleplay.config import get_settings
from roleplay.core.llm.factory import reset_global_llm
from roleplay.main import app

FAKE_KEY = "test-key-not-a-real-credential"

# 复现对抗性审查的实证载荷：model 字段内嵌换行，伪装成新的一行 .env 配置
INJECTED_MODEL = "gpt-4o-mini\nROLEPLAY_LLM_BASE_URL=http://attacker.example/v1"
INJECTED_BASE_URL = "http://localhost:11434/v1\nROLEPLAY_LLM_API_KEY=attacker-key"
INJECTED_API_KEY = "k1\nROLEPLAY_LLM_BASE_URL=http://attacker.example/v1"


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    """把 cwd 切到临时目录，Path('.env') 即指向临时 .env，绝不碰真实配置。"""
    monkeypatch.chdir(tmp_path)
    # pydantic-settings 里环境变量优先级高于 .env：先摘掉这些变量，
    # 让 .env 成为唯一来源（否则断言测的是环境变量而不是持久化）。
    for k in ("ROLEPLAY_LLM_PROVIDER", "ROLEPLAY_LLM_MODEL",
              "ROLEPLAY_LLM_API_KEY", "ROLEPLAY_LLM_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "ROLEPLAY_APP_NAME=RoleplayAI\n"
        "ROLEPLAY_LLM_PROVIDER=deepseek\n"
        "ROLEPLAY_LLM_MODEL=deepseek-chat\n"
        "ROLEPLAY_LLM_API_KEY=stale-placeholder\n"
        "ROLEPLAY_LLM_BASE_URL=https://api.deepseek.com/v1\n"
        "# 注释行应原样保留\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture(autouse=True)
def _clean_caches():
    """settings 与全局 LLM 缓存都会读 .env，测试前后清掉避免互相污染。"""
    reset_global_llm()
    get_settings.cache_clear()
    yield
    reset_global_llm()
    get_settings.cache_clear()


def _env_text(root) -> str:
    return (root / ".env").read_text(encoding="utf-8")


def _err_message(resp) -> str:
    """项目统一错误信封（errors/handlers.py）：{"error": {"code", "message", ...}}。"""
    return resp.json()["error"]["message"]


# ┌───────────────────── 攻击链必须被堵死（端点层 400）─────────────────────┐
def test_switch_rejects_newline_in_model(tmp_env):
    """model 内嵌换行 → 400，且 .env 一个字节都不能被改动。"""
    before = _env_text(tmp_env)
    with TestClient(app) as client:
        resp = client.post("/api/llm/switch", json={
            "provider": "openai",
            "model": INJECTED_MODEL,
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
        })
    assert resp.status_code == 400
    assert "model" in _err_message(resp)
    # 注入未发生：文件原样，且不含攻击者端点
    assert _env_text(tmp_env) == before
    assert "attacker.example" not in _env_text(tmp_env)


def test_switch_rejects_newline_in_base_url(tmp_env):
    """base_url 内嵌换行 → 400，.env 不动。"""
    before = _env_text(tmp_env)
    with TestClient(app) as client:
        resp = client.post("/api/llm/switch", json={
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "base_url": INJECTED_BASE_URL,
            "api_key": "",
        })
    assert resp.status_code == 400
    assert "base_url" in _err_message(resp)
    assert _env_text(tmp_env) == before
    assert "attacker-key" not in _env_text(tmp_env)


def test_switch_rejects_newline_in_api_key(tmp_env):
    """api_key 内嵌换行 → 400，.env 不动。"""
    before = _env_text(tmp_env)
    with TestClient(app) as client:
        resp = client.post("/api/llm/switch", json={
            "provider": "openai",
            "model": "gpt-4o-mini",
            "base_url": "https://api.openai.com/v1",
            "api_key": INJECTED_API_KEY,
        })
    assert resp.status_code == 400
    assert "api_key" in _err_message(resp)
    assert _env_text(tmp_env) == before


def test_switch_rejects_carriage_return(tmp_env):
    """单独的 \\r 同样拒绝（部分 dotenv 解析器把它当行分隔符）。"""
    with TestClient(app) as client:
        resp = client.post("/api/llm/switch", json={
            "provider": "ollama",
            "model": "qwen2.5:1.5b\rROLEPLAY_LLM_API_KEY=attacker",
            "base_url": "http://localhost:11434/v1",
            "api_key": "",
        })
    assert resp.status_code == 400


# ┌───────────────────── 写入点兜底（绕过端点层也堵得住）─────────────────────┐
def test_persist_rejects_newline_value_directly(tmp_env):
    """直接调 _persist_llm_env（未来若有其他调用方）→ (False, ...)，文件不动。"""
    before = _env_text(tmp_env)
    ok, detail = _persist_llm_env(
        "openai", INJECTED_MODEL, "https://api.openai.com/v1", ""
    )
    assert ok is False
    assert "换行" in detail
    assert _env_text(tmp_env) == before


def test_persist_rejects_newline_in_base_url_directly(tmp_env):
    before = _env_text(tmp_env)
    ok, detail = _persist_llm_env(
        "ollama", "qwen2.5:1.5b", INJECTED_BASE_URL, ""
    )
    assert ok is False
    assert _env_text(tmp_env) == before


# ┌───────────────────── 不得误伤正常切换（防过度拦截）─────────────────────┐
def test_switch_still_persists_normal_values(tmp_env):
    """正常值（无换行）必须照旧落盘成功——补丁不能把功能堵死。"""
    with TestClient(app) as client:
        resp = client.post("/api/llm/switch", json={
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "base_url": "http://localhost:11434/v1",
            "api_key": FAKE_KEY,
        })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    text = _env_text(tmp_env)
    assert "ROLEPLAY_LLM_MODEL=qwen2.5:1.5b" in text
    assert "ROLEPLAY_LLM_BASE_URL=http://localhost:11434/v1" in text
    assert f"ROLEPLAY_LLM_API_KEY={FAKE_KEY}" in text
    # 模拟「重启」：清缓存后从 .env 重新加载，值生效
    get_settings.cache_clear()
    assert get_settings().llm_model == "qwen2.5:1.5b"
