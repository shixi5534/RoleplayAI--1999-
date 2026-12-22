"""应用入口：FastAPI 应用工厂 + 生命周期 + 路由装配。

启动：uvicorn roleplay.main:app --reload --port 8000
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .api.characters import router as characters_router
from .api.chat import router as chat_router
from .api.deps import build_orchestrator
from .api.desktop_pet import router as desktop_pet_router
from .api.knowledge import router as knowledge_router
from .api.llm_config import router as llm_config_router
from .api.sessions import router as sessions_router
from .api.voice import router as voice_router
from .api.voice_center import router as voice_center_router
from .config import get_settings
from .core.knowledge import build_services
from .core.voice import build_voice_service
from .errors.handlers import register_exception_handlers
from .middleware import RequestLoggingMiddleware, SecurityHeadersMiddleware

logger = logging.getLogger(__name__)


def _cors_allow_origins(settings) -> tuple[list[str], bool]:
    """解析 CORS 配置。

    规范约束：Access-Control-Allow-Origin: * 与 Access-Control-Allow-Credentials: true
    是非法组合（浏览器拒绝，部分框架静默无视即变可利用）。因此：
    - 通配 '*' → 返回 ["*"] 且 credentials=False；
    - 显式源列表 → 返回该列表且 credentials=True（Starlette 会按匹配源回写并加 Vary: Origin）。
    """
    raw = (settings.cors_origins or "").strip()
    if raw in ("", "*"):
        return ["*"], False
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    return origins, True


class NoCacheMiddleware(BaseHTTPMiddleware):
    """静态资源缓存策略：HTML 不缓存，子资源走协商缓存。

    审查 P2-4：原实现给**所有**前端资源（含 assets/lib 下几百 KB 的 pixi、
    spine、live2d 模型约 45 MB）都返回 `no-store`，每次打开页面都全量重下。
    现在区分两类：

    - HTML（`/`、`/index.html`、`*.html`）：仍 `no-store`——入口必须每次拿新的，
      否则改了 `?v=` 也加载不到；
    - 其余静态子资源：`no-cache`（存但每次协商，未变返回 304）。因为文件名带
      `?v=N`、且 ETag/Last-Modified 由 StaticFiles 正常发，命中 304 时几乎零流量。

    注意 `no-cache` 不等于「不缓存」，是「使用前必须重新验证」——这正是「改了 JS
    立刻生效」与「不重复下载 45 MB」两者兼得的做法。
    """

    _NO_CACHE_SUFFIXES = (".html",)
    _STATIC_PREFIXES = ("/assets/", "/js/", "/shared/", "/vendor/", "/css/")

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path in ("/", "/index.html") or path.endswith(self._NO_CACHE_SUFFIXES):
            response.headers["Cache-Control"] = "no-store, max-age=0"
            try:
                response.headers.delete("etag")
                response.headers.delete("last-modified")
            except Exception:
                pass
        elif path.startswith(self._STATIC_PREFIXES) or path.endswith(
            (".js", ".css", ".json", ".map", ".png", ".jpg", ".webp", ".moc3")
        ):
            # 协商缓存：保留 ETag/Last-Modified，让浏览器用 304 复用
            response.headers["Cache-Control"] = "no-cache"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动期：预热配置（校验 env / .env）+ 基础日志
    settings = get_settings()
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # 装配重型依赖并存入 app.state，供路由通过 Depends 注入
    services = build_services(settings)
    app.state.services = services
    app.state.orchestrator = build_orchestrator(settings, services=services)
    logger.info("RoleplayAI 启动，provider=%s", settings.llm_provider)
    # 声音中心：autostart 时预建服务实例并托管拉起 Audio8 推理。
    if settings.voice_audio8_autostart:
        # 默认关闭：它要占几个 GB 显存，且模型加载要几十秒，
        # 不该在用户没打算用语音时无脑拉起来。
        # 配了 autostart 却没配命令时只告警不阻塞主程序启动 ——
        # 语音是附加能力，不能因为它起不来就让整个应用打不开。
        try:
            voice_service = build_voice_service(settings)
            app.state.voice_service = voice_service
            app.state.voice_service_settings = settings
            started = voice_service.audio8_process.start()
            if started.get("ok"):
                logger.info("Audio8 推理服务已托管启动：%s", started.get("detail"))
            else:
                logger.warning(
                    "Audio8 自动启动未生效：%s（语音仍可用 Edge / 原声）",
                    started.get("detail"),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Audio8 自动启动异常，已跳过：%s", exc)
    # QQ 渠道（NapCatQQ / OneBot v11）：默认关闭，开启后独立任务运行，复用 Orchestrator
    if settings.qq_enabled:
        # 按需导入（审查 P1-3）：qq_onebot 顶层 `import websockets`，而 websockets
        # 是可选依赖（pyproject 的 extras.qq）。此前 main.py 无条件顶层导入，
        # 按 README 的 `pip install -e ".[dev]"` 装完后 `import roleplay.main`
        # 直接 ModuleNotFoundError，与 qq_enabled 是否开启无关。
        try:
            from .channels.qq_onebot import start_qq_channel
        except ModuleNotFoundError as exc:  # 缺 websockets 等可选依赖
            logger.error(
                "QQ 渠道已开启但缺少依赖，任务未启动：%s（请安装 pip install -e \".[qq]\"）",
                exc,
            )
        else:
            app.state.qq_task = asyncio.create_task(
                start_qq_channel(app), name="qq-channel"
            )
            logger.info("QQ 渠道任务已启动（NapCat: %s）", settings.qq_napcat_ws_url)
    yield
    # 关闭顺序（审查 P3）：先停 QQ 渠道任务，再等在途记忆抽取，最后关 LLM 客户端。
    # 旧顺序先 aclose LLM 再取消 QQ 任务，在途的 QQ 请求会打到已关闭的连接池上；
    # 记忆抽取已后台化（审查 P2-4），不先等它落地同样会打到已关闭的客户端。
    qq_task = getattr(app.state, "qq_task", None)
    if qq_task is not None:
        qq_task.cancel()
        try:
            await qq_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    orch = getattr(app.state, "orchestrator", None)
    if orch is not None:
        drain = getattr(orch, "drain_memory_work", None)
        if drain is not None:
            try:
                await asyncio.wait_for(drain(), timeout=10.0)
            except (asyncio.CancelledError, Exception) as exc:  # noqa: BLE001
                logger.warning("等待记忆抽取任务结束时出错：%s", exc)
    # 关闭期：释放 LLM 客户端连接池（若有），并清空构建缓存
    if orch is not None:
        aclose = getattr(orch._llm, "aclose", None)
        if aclose:
            try:
                await aclose()
            except Exception as exc:  # noqa: BLE001
                logger.warning("关闭 LLM 客户端时出错：%s", exc)
    # 释放 factory 缓存的全局 LLM 客户端（与注入的 _llm 可能同一实例，幂等）
    from .core.llm.factory import aclose_global_llm
    try:
        await aclose_global_llm()
    except Exception as exc:  # noqa: BLE001
        logger.warning("关闭全局 LLM 缓存时出错：%s", exc)
    # 释放知识层资源（Ollama 嵌入器 AsyncClient 等）
    services = getattr(app.state, "services", None)
    if services is not None:
        aclose_services = getattr(services, "aclose", None)
        if aclose_services:
            try:
                await aclose_services()
            except Exception as exc:  # noqa: BLE001
                logger.warning("关闭知识层资源时出错：%s", exc)
    logger.info("RoleplayAI 已关闭")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        description=(
            "角色扮演 AI 整合服务：RAG 检索增强 + 情感编排 + Live2D 表现层对接。"
            "提供 /chat（同步）与 /chat/stream（SSE 流式）两类对话接口，"
            "以及 /api/knowledge 知识库管理、/api/characters 多角色人设等。\n\n"
            "SSE 事件契约：emotion → chunk* → done（done 含 follow_ups 与 live2d 映射）。"
        ),
    )

    # CORS：支持前后端分离部署。通配 '*' 不带凭据；显式源列表才带凭据。
    allow_origins, allow_credentials = _cors_allow_origins(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestLoggingMiddleware)
    if settings.static_no_cache:
        # 本地开发默认禁用前端缓存；生产部署可设 ROLEPLAY_STATIC_NO_CACHE=false
        app.add_middleware(NoCacheMiddleware)
    app.include_router(chat_router)
    app.include_router(characters_router)
    app.include_router(knowledge_router)
    app.include_router(llm_config_router)
    app.include_router(sessions_router)
    app.include_router(voice_router)
    app.include_router(voice_center_router)
    app.include_router(desktop_pet_router)

    @app.get("/health", tags=["meta"])
    async def health() -> dict:
        """健康检查 + 降级计数（审查 P2-5）。

        降级计数暴露 `degraded`（按 scope 分组）与 `degraded_total`：
        检索通道、记忆抽取等局部故障过去只打一行 warning，运维侧看不到；
        现在可以据此判断「功能正在静默降级」而不是「一切正常」。
        """
        from .core.degrade import snapshot, total

        return {"status": "ok", "degraded": snapshot(), "degraded_total": total()}

    # 本地说明文档：让安装引导可以直接打开仓库内 docs 文件（避免跳到外部 GitHub）。
    # ⚠ URL 路径（/docs/DESKTOP_PET_DESIGN.md）与前端 `frontend/js/desktop-pet.js` 的
    #   `./docs/DESKTOP_PET_DESIGN.md` 必须保持一致，**不随磁盘目录调整而改**；
    #   只有下面的磁盘路径跟随文档分类（docs/voice-desktop/pet-design/）。
    @app.get("/docs/DESKTOP_PET_DESIGN.md", include_in_schema=False)
    async def desktop_pet_docs():
        docs_file = (Path(__file__).resolve().parent.parent.parent
                     / "docs" / "voice-desktop" / "pet-design" / "DESKTOP_PET_DESIGN.md")
        if docs_file.is_file():
            return FileResponse(str(docs_file), media_type="text/markdown; charset=utf-8")
        return PlainTextResponse("未找到本地说明文件", status_code=404)

    # 专用路径必须先于根通配挂载注册，否则 /v2 会被根 StaticFiles 截获。
    frontend_v2_dir = (
        Path(__file__).resolve().parent.parent.parent / "frontend-v2" / "dist"
    )
    if frontend_v2_dir.is_dir():
        app.mount(
            "/v2",
            StaticFiles(directory=str(frontend_v2_dir), html=True),
            name="frontend-v2",
        )

    repo_root = Path(__file__).resolve().parent.parent.parent
    frontend_dir = repo_root / "frontend"
    # V3 是新的默认前端；它复用旧目录里的 Live2D 运行时、模型与贴图，但
    # 页面、状态、样式和交互代码完全独立（构建产物位于 frontend-v3/dist）。
    frontend_v3_dir = repo_root / "frontend-v3" / "dist"

    # 旧版资源是模型/动作数据的只读来源，也保证 /v2 仍可独立打开。
    legacy_assets_dir = frontend_dir / "assets"
    if legacy_assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(legacy_assets_dir)),
            name="live2d-assets",
        )
    legacy_js_dir = frontend_dir / "js"
    if legacy_js_dir.is_dir():
        app.mount(
            "/js",
            StaticFiles(directory=str(legacy_js_dir)),
            name="legacy-js",
        )
    if frontend_dir.is_dir():
        # 旧页面保留兼容入口，但不再占用根路径。
        app.mount(
            "/legacy",
            StaticFiles(directory=str(frontend_dir), html=True),
            name="legacy-frontend",
        )

    # 前端静态托管：同源访问，免跨域与额外静态服务器。
    # 挂载在 API 路由之后，/chat 等接口优先匹配。V3 构建产物存在时占据根
    # 路径；源码检出但尚未构建时回退到旧首页，保证服务仍能启动。
    # V4（浮窗手记）只是审美原型，挂在 /v4/，不抢默认根路径。
    frontend_v4_dir = repo_root / "frontend-v4" / "dist"
    if frontend_v4_dir.is_dir():
        app.mount(
            "/v4",
            StaticFiles(directory=str(frontend_v4_dir), html=True),
            name="frontend-v4",
        )
    if frontend_v3_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_v3_dir), html=True), name="frontend-v3")
    elif frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()
