"""文本嵌入端口。

- OllamaEmbedder：调用本地 Ollama 的 /api/embed（如 nomic-embed-text），真实语义向量。
- HashingEmbedder：零依赖的特征哈希兜底，Ollama 不可用时保证系统仍可运行（检索质量较低）。

build_embedder 在启动时探测 Ollama 可用性，失败自动回退 hashing，保证单进程内向量一致。

并发模型（两条路径，各持一个**持久**连接池）：
- 异步路径（请求处理期）：httpx.AsyncClient，提供 async aembed / aembed_query，
  由 KnowledgeBase.asearch / aadd 在事件循环内 await 调用，不阻塞事件循环。
- 同步路径（离线脚本 / 测试 / ``asyncio.to_thread`` 内的检索）：httpx.**同步**
  Client（:meth:`_get_sync_client`）。

两条路径**不能共用同一个客户端**：httpx.AsyncClient 的连接池绑定创建它的事件循环，
跨 loop 复用会抛「Event loop is closed」；而同步路径会在多个 asyncio.run() 之间反复
被调用（每个 loop 都是新的），所以历史上只能"每次新建客户端"，实测每次白付约
300 ms 的 TCP+TLS 握手（单次查询嵌入 360 ms → 直连复用仅 61 ms）。
改用同步 httpx.Client 后，它不依赖任何事件循环，可长期复用，同步路径的延迟随之回落。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
from abc import ABC, abstractmethod
from typing import List

import httpx

from ...config import Settings, get_settings

logger = logging.getLogger(__name__)


class EmbedderPort(ABC):
    @abstractmethod
    def embed(self, texts: List[str]) -> List[List[float]]:
        """批量将文本（文档侧）转为向量（同步路径：离线/测试）。"""

    async def aembed(self, texts: List[str]) -> List[List[float]]:
        """异步批量嵌入（请求路径，避免阻塞事件循环）。默认回退到线程池跑同步实现。"""
        return await asyncio.to_thread(self.embed, texts)

    def embed_query(self, text: str) -> List[float]:
        """查询侧嵌入（同步）。非对称检索模型（如 nomic）可覆写加任务前缀；
        默认与文档侧一致，保证对称模型/哈希兜底行为不变。"""
        return self.embed([text])[0]

    async def aembed_query(self, text: str) -> List[float]:
        """查询侧嵌入（异步）。默认回退到线程池跑同步实现。"""
        return (await self.aembed([text]))[0]

    @property
    @abstractmethod
    def dim(self) -> int:
        """向量维度。"""

    @property
    def name(self) -> str:
        return "embedder"

    @property
    def degraded(self) -> bool:
        """是否处于降级态：配置要求语义嵌入（ollama）却探测失败、被迫回退哈希兜底。
        显式配置 offline/hashing 不算降级。生产启动时可据此告警或拒绝服务。"""
        return False


class HashingEmbedder(EmbedderPort):
    """特征哈希向量（定长、确定性、零依赖）。离线兜底用。"""

    _TOKEN = re.compile(r"[A-Za-z0-9_]+|[一-鿿]")

    def __init__(self, dim: int | None = None) -> None:
        # 维度默认取自配置 embed_dim（768）；显式传入时优先（测试常用小维度加速）。
        self._dim = dim if dim is not None else get_settings().embed_dim
        # 降级标记：仅当「配置要求 ollama 却探测失败被迫回退」时为 True；
        # 显式 offline/hashing 配置不算降级（保持 False）。
        self._degraded = False
        self._degraded_reason = ""

    def embed(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        for t in texts:
            vec = [0.0] * self._dim
            toks = self._TOKEN.findall((t or "").lower())
            if not toks:
                toks = [t or " "]
            for tok in toks:
                h = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
                idx = h % self._dim
                vec[idx] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def name(self) -> str:
        return "hashing"

    @property
    def degraded(self) -> bool:
        return self._degraded

    @property
    def degraded_reason(self) -> str:
        return self._degraded_reason


class OllamaEmbedder(EmbedderPort):
    """Ollama /api/embed 嵌入（异步优先，httpx.AsyncClient）。"""

    # 单批最大文本数：CPU 推理下大批量易超时，分批稳妥
    _BATCH = 16

    def __init__(self, model: str, base_url: str, timeout: float = 60.0) -> None:
        self._model = model
        self._url = base_url.rstrip("/") + "/api/embed"
        self._timeout = timeout
        self._dim: int | None = None
        self._lock = threading.Lock()
        # 请求路径（事件循环内）复用 AsyncClient 连接池。
        self._client: httpx.AsyncClient | None = None
        # 记录创建该客户端时的事件循环：httpx 连接池绑定 loop，跨 loop 复用会抛
        # 「Event loop is closed」（多轮 asyncio.run / 每个 TestClient 上下文新建 loop
        # 的场景实测复现）。loop 变更时重建，生产单长驻 loop 行为不变。
        self._client_loop: asyncio.AbstractEventLoop | None = None
        # 同步路径（离线脚本 / 测试 / asyncio.to_thread 内的检索）专用持久连接池。
        # 必须用**同步** httpx.Client：它不绑定事件循环，才能跨多次 asyncio.run 复用。
        # 历史写法每次新建 AsyncClient，实测单次查询白扔 ~300 ms（详见 _get_sync_client）。
        self._sync_client: httpx.Client | None = None
        # 同步池用**独立**的锁：`dim` 属性持有 self._lock 期间会调 _probe_dim → _call
        # → _get_sync_client，若共用 self._lock（threading.Lock 不可重入）会当场死锁。
        self._sync_lock = threading.Lock()
        self._closed = False

    def _get_client(self) -> httpx.AsyncClient:
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        with self._lock:
            if self._closed:
                raise RuntimeError("OllamaEmbedder 已关闭")
            stale = self._client is not None and (
                (loop is not None and self._client_loop is not loop)
                or (self._client_loop is not None and self._client_loop.is_closed())
            )
            if stale:
                logger.warning(
                    "OllamaEmbedder 检测到事件循环变更/已关闭，重建 HTTP 连接池"
                )
                self._client = None
                self._client_loop = None
            if self._client is None:
                self._client = httpx.AsyncClient(timeout=self._timeout)
                self._client_loop = loop
            return self._client

    async def aclose(self) -> None:
        """关闭长生命周期连接池（应用 shutdown 时调用）。"""
        with self._lock:
            client, self._client = self._client, None
            self._client_loop = None
            self._closed = True
        with self._sync_lock:
            sync_client, self._sync_client = self._sync_client, None
        if client is not None:
            await client.aclose()
        # 同步池的 close 是阻塞的（关 socket），放到线程里避免卡事件循环。
        if sync_client is not None:
            await asyncio.to_thread(sync_client.close)

    async def _acall_with(
        self, texts: List[str], client: httpx.AsyncClient
    ) -> List[List[float]]:
        """真正的 HTTP 调用，按 _BATCH 分批，避免大批量导入超时。"""
        out: List[List[float]] = []
        for start in range(0, len(texts), self._BATCH):
            batch = texts[start : start + self._BATCH] or [""]
            try:
                resp = await client.post(
                    self._url, json={"model": self._model, "input": batch}
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"Ollama 嵌入调用失败：{exc}") from exc
            if not isinstance(data, dict):
                raise RuntimeError("Ollama 嵌入响应格式非法")
            embs = data.get("embeddings") or []
            if len(embs) != len(batch):
                raise RuntimeError("Ollama 嵌入返回数量与输入不匹配")
            out.extend(embs)
        return out

    async def _acall(self, texts: List[str]) -> List[List[float]]:
        """请求路径的批量嵌入：复用持久 AsyncClient 连接池。"""
        return await self._acall_with(texts, self._get_client())

    def _scall_with(
        self, texts: List[str], client: httpx.Client
    ) -> List[List[float]]:
        """同步版 ``_acall_with``：分批、同样的错误语义，只是不发协程。

        与异步版逐行对应（分批大小、错误文案、返回数量校验完全一致），
        差别仅在用同步 ``httpx.Client``。**不要**把这里改回"经事件循环跑 AsyncClient"，
        原因见 :meth:`_get_sync_client` 的注释。
        """
        out: List[List[float]] = []
        for start in range(0, len(texts), self._BATCH):
            batch = texts[start : start + self._BATCH] or [""]
            try:
                resp = client.post(
                    self._url, json={"model": self._model, "input": batch}
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"Ollama 嵌入调用失败：{exc}") from exc
            if not isinstance(data, dict):
                raise RuntimeError("Ollama 嵌入响应格式非法")
            embs = data.get("embeddings") or []
            if len(embs) != len(batch):
                raise RuntimeError("Ollama 嵌入返回数量与输入不匹配")
            out.extend(embs)
        return out

    def _get_sync_client(self) -> httpx.Client:
        """同步路径的持久连接池（**性能关键**，见下方量测）。

        为什么不用 ``asyncio.run(AsyncClient)`` 复用异步池（历史写法）：
        httpx 的 AsyncClient 连接池绑定创建它的那个事件循环，跨 loop 复用会抛
        「Event loop is closed」。而 ``asyncio.run`` 每次调用都新建并销毁一个 loop，
        于是同步路径只能"每次新建客户端"——**每次都要重新做 TCP 握手 + TLS，
        实测单次查询嵌入 360 ms，其中约 300 ms 全是这个开销**（直连复用连接仅 61 ms）。

        同步 ``httpx.Client`` 的连接池不依赖任何事件循环，可在多个线程间长期复用，
        因此这里独立持有一个：既保留同步 API（离线脚本/测试/``asyncio.to_thread``
        里的检索路径都要用），又拿回连接复用。
        """
        with self._sync_lock:
            if self._closed:
                raise RuntimeError("OllamaEmbedder 已关闭")
            if self._sync_client is None:
                # 连接池容量与异步侧一致（默认 100）；keepalive 避免空闲后重连。
                self._sync_client = httpx.Client(
                    timeout=self._timeout,
                    limits=httpx.Limits(
                        max_connections=100, max_keepalive_connections=20
                    ),
                )
            return self._sync_client

    def _call(self, texts: List[str]) -> List[List[float]]:
        """同步路径：离线脚本 / 测试 / ``asyncio.to_thread`` 内的检索。

        走持久同步连接池（:meth:`_get_sync_client`），不再每次新建客户端。
        """
        return self._scall_with(texts, self._get_sync_client())

    def _probe_dim(self) -> None:
        vec = self._call(["维度探测"])[0]
        self._dim = len(vec)

    def _prefixed(self, text: str, role: str) -> str:
        """nomic-embed-text 系列为非对称检索模型，需任务前缀才能发挥检索性能：
        文档侧 search_document: / 查询侧 search_query:。其它模型不加前缀。"""
        if "nomic" in self._model.lower():
            return f"{role}: {text}"
        return text

    def embed(self, texts: List[str]) -> List[List[float]]:
        items = [self._prefixed(t, "search_document") for t in (texts or [""])]
        return self._call(items)

    async def aembed(self, texts: List[str]) -> List[List[float]]:
        items = [self._prefixed(t, "search_document") for t in (texts or [""])]
        return await self._acall(items)

    def embed_query(self, text: str) -> List[float]:
        return self._call([self._prefixed(text, "search_query")])[0]

    async def aembed_query(self, text: str) -> List[float]:
        return (await self._acall([self._prefixed(text, "search_query")]))[0]

    @property
    def dim(self) -> int:
        if self._dim is None:
            with self._lock:
                if self._dim is None:
                    self._probe_dim()
        return self._dim

    @property
    def name(self) -> str:
        return f"ollama:{self._model}"


def build_embedder(settings: Settings | None = None) -> EmbedderPort:
    """按配置构建嵌入器：优先 Ollama，探测不可用时回退 hashing。"""
    s = settings or get_settings()
    if s.embedder == "ollama":
        base = s.ollama_base_url or s.llm_base_url or "http://localhost:11434"
        # llm_base_url 常带 OpenAI 兼容后缀 /v1，但 /api/embed 是 Ollama 原生接口，
        # 直接拼接会得到 /v1/api/embed → 404，这里剥离后缀。
        base = re.sub(r"/v1/?$", "", base.rstrip("/"))
        emb = OllamaEmbedder(model=s.embed_model, base_url=base, timeout=60.0)
        try:
            _ = emb.dim  # 触发探测（冷启动阶段完成维度探测，失败直接回退 hashing）
            logger.info("嵌入器：使用 Ollama (%s, dim=%d)", s.embed_model, emb.dim)
            # 探测到的真实维度同步回配置，供下游组件保持一致（frozen 配置做受控写回）
            try:
                object.__setattr__(s, "embed_dim", emb.dim)
            except Exception:  # noqa: BLE001
                pass
            return emb
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "嵌入器降级：Ollama 嵌入不可用，回退 hashing 嵌入（语义检索将静默失效）。"
                "原因：%s｜ollama_base=%s｜处置：确认 ollama 可用后重启进程。",
                exc, base,
            )
            hashing = HashingEmbedder(dim=s.embed_dim)
            hashing._degraded = True
            hashing._degraded_reason = f"ollama_probe_failed: {exc}"
            return hashing
    logger.info("嵌入器：使用 hashing（离线兜底）")
    return HashingEmbedder(dim=s.embed_dim)
