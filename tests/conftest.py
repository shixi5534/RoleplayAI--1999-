"""测试公共夹具。

- 固定为离线 mock 配置（不依赖任何 API Key / 网络）。
- 将 src/ 加入 sys.path，无需先 pip install 即可导入 roleplay 包。
- 提供 detector / orchestrator / client 三个核心 fixture。
"""
import os
import sys
import tempfile
from pathlib import Path

# 在任何 app 模块导入前固定配置
# 用直接赋值（而非 setdefault）确保覆盖任何已存在的环境变量，强制离线、跳过 Ollama 探测
os.environ["ROLEPLAY_LLM_PROVIDER"] = "mock"
os.environ["ROLEPLAY_RAG_IMPL"] = "memory"
os.environ["ROLEPLAY_EMBEDDER"] = "hashing"
# 离线硬约束（QA 2026-09-29 补充）：此前只固定了 provider，未固定 base_url/模型，
# 于是任何「带 llm override 但缺 base_url」的用例都会回退到本机 .env 的全局网关
# 并真发 HTTP 请求（实测拿到 401 → 502），测试结果随本机 .env 漂移。
# 这里显式钉死为本地 mock，保证「离线、零外部依赖」的承诺在任何机器上都成立。
os.environ["ROLEPLAY_LLM_MODEL"] = "mock-model"
os.environ["ROLEPLAY_LLM_BASE_URL"] = "http://127.0.0.1:9/v1"  # 保留端口，不可能连上
os.environ["ROLEPLAY_LLM_API_KEY"] = ""
os.environ["ROLEPLAY_ENABLE_EMOTION"] = "true"
os.environ["ROLEPLAY_ENABLE_LIVE2D"] = "false"
os.environ["ROLEPLAY_ENABLE_WEB"] = "false"  # 测试不联网，避免网络超时拖慢/挂起
os.environ["ROLEPLAY_EMOTION_DETECTOR"] = "keyword"  # 测试默认最快路径（不触发 LLM/分类器）
# 用户画像：固定测试配置（提取节奏 2 轮加速验证；LLM 层 mock 模式零外发）
os.environ["ROLEPLAY_PROFILE_ENABLED"] = "true"
os.environ["ROLEPLAY_PROFILE_EXTRACT_EVERY"] = "2"
os.environ["ROLEPLAY_PROFILE_TOP_K"] = "3"
os.environ["ROLEPLAY_PROFILE_MAX_ITEMS"] = "200"
os.environ["ROLEPLAY_PROFILE_LLM_TIMEOUT"] = "8.0"
os.environ["ROLEPLAY_PROFILE_SYNONYM_THRESHOLD"] = "0.85"
os.environ["ROLEPLAY_PROFILE_REMINDER_DAYS"] = "3"
os.environ["ROLEPLAY_PROFILE_NAMESPACE"] = "profile"

# 检索层功能开关：钉死为「代码默认值（全关）」，理由与上面 LLM 端点完全相同 ——
# 这些开关平时写在开发机 .env 里用于联调（例如本机把 graph_enabled /
# compendium_enabled 打开做四路对照），若不钉死，测试结果会随本机 .env 漂移：
# test_rag_graphrag_audit::test_lore_graph_search_is_wired_into_runtime 断言
# 「默认必须关闭（零回归）」，一旦 .env 打开图谱就会假失败。
# 需要验证「打开后」的行为请用显式参数构造，不要依赖环境变量。
os.environ["ROLEPLAY_PLOT_GRAPH_ENABLED"] = "false"
os.environ["ROLEPLAY_GRAPH_ENABLED"] = "false"
os.environ["ROLEPLAY_COMPENDIUM_ENABLED"] = "false"

# 持久化目录指向临时目录：避免加载/污染真实 ./data（尤其 smoke 测试遗留数据），
# 同时让每次 app 构建只需种子一个人设，显著提速并保持用例隔离。
_TMP = Path(tempfile.mkdtemp(prefix="roleplay_test_"))
os.environ["ROLEPLAY_KNOWLEDGE_DIR"] = str(_TMP / "knowledge")
os.environ["ROLEPLAY_CHARACTERS_DIR"] = str(_TMP / "characters")
os.environ["ROLEPLAY_SESSION_MEMORY_DIR"] = str(_TMP / "sessions")
# 声音中心数据（档案/参考音频/绑定/合成缓存）同样指向临时目录：
# 否则测试会上传参考音频到真实 data/voice，把用户声纹和缓存留在仓库里。
os.environ["ROLEPLAY_VOICE_DATA_DIR"] = str(_TMP / "voice")
# 声音引擎钉死为默认值（edge + 空地址）。本机 .env 已经指向真实的 Audio8
# 服务（127.0.0.1:9880），不钉死的话 Settings() 会连上去真做 GPU 推理：
# 测试要么跑几十秒，要么因为服务没开而 503，结果随机器状态漂移。
# 需要验 Audio8 的用例请显式构造 Settings(...) 或在用例内 override。
os.environ["ROLEPLAY_VOICE_ENGINE"] = "edge"
os.environ["ROLEPLAY_VOICE_AUDIO8_BASE_URL"] = ""

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.emotion.detector import KeywordEmotionDetector  # noqa: E402
from roleplay.core.llm.mock import MockLLMProvider  # noqa: E402
from roleplay.core.rag.memory import InMemoryVectorStore  # noqa: E402
from roleplay.core.orchestrator import ChatOrchestrator  # noqa: E402


@pytest.fixture
def settings():
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture
def detector():
    return KeywordEmotionDetector(enabled=True)


@pytest.fixture
def orchestrator():
    orch = ChatOrchestrator(
        llm=MockLLMProvider(),
        emotion=KeywordEmotionDetector(enabled=True),
        rag=InMemoryVectorStore(),
        enable_emotion=True,
    )
    orch._rag.add(
        ["我喜欢在雨天散步，听雨声很放松。", "工作压力大时可以深呼吸放松。"]
    )
    return orch


@pytest.fixture
def client():
    from roleplay.api.deps import build_orchestrator
    from roleplay.main import app

    # TestClient 上下文会触发 lifespan，自动把编排器装配进 app.state
    with TestClient(app) as c:
        yield c
