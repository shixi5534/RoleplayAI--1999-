"""本地服务地址规范化：把 ``localhost`` 换成 ``127.0.0.1``。

## 为什么需要（2026-12-08 实测）

Windows 上 ``localhost`` 同时解析成 IPv6 ``::1`` 和 IPv4 ``127.0.0.1``
（``socket.getaddrinfo`` 返回两者，``::1`` 在前）。而 Ollama / Audio8 这类本地
推理服务默认**只监听 IPv4**。于是每一次**新建** TCP 连接都要：

1. 先连 ``[::1]:11434`` → 无人监听，等 SYN 重试/超时；
2. 再回退连 ``127.0.0.1:11434`` → 成功。

实测（本机，Ollama 空载）：

===============================  ============
连接方式                           耗时
===============================  ============
``localhost:11434`` 首次连接       **2069 ms**
``127.0.0.1:11434`` 首次连接            0.3 ms
``localhost`` + 持久连接池第 2 次        59.5 ms
``127.0.0.1`` + 持久连接池第 2 次        58.5 ms
===============================  ============

**关键结论**：这 2 秒只在「建连接」时付一次，一旦连接池热了就不再有。
但它落在两个最刺眼的地方：

- 应用**冷启动**时（``build_embedder`` 会做一次维度探测 → 建连接 → +2.0s）；
- 每个**新进程/新测试会话**的第一次检索。

而且它是**静默的**：没有任何日志、没有任何错误，只是"启动慢两秒"。
这类"环境依赖的固定税"最难归因，所以值得显式消掉。

## 为什么不直接改 .env

改 ``ROLEPLAY_OLLAMA_BASE_URL=http://127.0.0.1:11434`` 也能解决，但：

1. 存量部署（含本仓库的 ``.env``、``.env.example``、各种脚本默认值、
   文档里的示例）全都写着 ``localhost``，要让所有人生效必须改全部；
2. ``localhost`` 在**只监听 IPv6** 的服务上反而是对的——硬改会反向破坏；
3. 用户手写 ``localhost`` 是合理的，程序应当自己处理好。

因此做成**运行时规范化**：只在「确认 ``localhost`` 解析出的 IPv4 回环可达」时
才替换。判定本身要有成本上限（不能为了省 2 秒先花 2 秒去探测）。

## 判定策略（顺序很重要）

1. 只处理精确的 ``localhost`` 主机名（含 ``localhost:port``）；其它主机名
   一律原样返回——``myhost.local``、容器别名、远程端点都不碰。
2. 若已显式给出 IPv4 字面量（``127.0.0.1``）或 IPv6 字面量，不处理。
3. 用 ``socket.getaddrinfo`` 看 ``localhost`` 是否**同时**解析出回环 IPv4 与
   回环 IPv6。**只有两者并存时才替换** —— 这保证：
   - 纯 IPv4 环境（只解析出 127.0.0.1）：原样返回，没有收益也没有风险；
   - 纯 IPv6 环境（只解析出 ::1）：原样返回，不破坏；
   - 双栈环境（本仓库实测情形）：换成 127.0.0.1，跳过注定失败的 IPv6 尝试。
4. 用 ``connect_ex`` 做一次**毫秒级**可达性抽查（超时 50 ms）。若 IPv4 端口不可达
   就原样返回——避免"服务明明只跑在 IPv6 上，却被我们改坏"。
5. 结果缓存：同一 ``host:port`` 只判定一次。判定只做 DNS + 一次非阻塞 connect，
   但 50 ms 也不该每请求付一次。

**这是一个纯优化，任何一步不确定都必须返回原值。** 语义上 ``localhost`` 与
``127.0.0.1`` 在双栈机器上等价（都指本机回环），所以替换不改变"连的是谁"，
只改变"先试哪个地址族"。
"""
from __future__ import annotations

import logging
import socket
import threading

logger = logging.getLogger(__name__)

__all__ = ["clear_normalize_cache", "normalize_local_url"]

_CACHE: dict[str, str] = {}
_LOCK = threading.Lock()

#: 精确匹配的主机名白名单。刻意只放 ``localhost``：
#: ``127.0.0.1`` 已是字面量、无需处理；其它别名语义不确定（可能指向别的机器）。
_LOOPBACK_HOSTS = frozenset({"localhost"})

#: 可达性抽查超时（秒）。50 ms 足够本机回环三次握手（实测 0.3 ms），
#: 又短到"即使失败也几乎无感"。
_PROBE_TIMEOUT = 0.05


def _split_host_port(url: str) -> tuple[str, str, int | None] | None:
    """把 ``scheme://host[:port][/path]`` 拆成 (scheme_prefix, host, port)。

    返回 ``scheme_prefix`` 形如 ``"http://"``，便于原样拼回。
    不是 http(s) URL 或没有主机名 → ``None``（调用方原样返回）。
    """
    for scheme in ("http://", "https://"):
        if url.lower().startswith(scheme):
            rest = url[len(scheme):]
            prefix = url[: len(scheme)]
            break
    else:
        return None
    # 去掉 path/query，只留 authority
    authority = rest.split("/", 1)[0]
    if not authority:
        return None
    host, sep, port_s = authority.partition(":")
    if not host:
        return None
    port: int | None = None
    if sep:
        try:
            port = int(port_s.split("/", 1)[0])
        except ValueError:
            return None
    return prefix, host, port


def _has_loopback(infos, family: int, want_v6: bool) -> bool:
    for info in infos:
        if info[0] != family:
            continue
        sockaddr = info[4]
        addr = sockaddr[0]
        if want_v6:
            if addr in ("::1", "0:0:0:0:0:0:0:1"):
                return True
        elif addr.startswith("127."):
            return True
    return False


def _ipv4_port_reachable(host: str, port: int) -> bool:
    """毫秒级抽查：IPv4 回环端口是否有人在听。任何异常都视为不可达。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(_PROBE_TIMEOUT)
            return sock.connect_ex((host, port)) == 0
    except OSError:
        return False


def normalize_local_url(url: str, *, default_port: int | None = None) -> str:
    """把双栈机器上的 ``localhost`` URL 规范成 ``127.0.0.1``。

    无法确定时**原样返回**——本函数是纯优化，不允许改变语义。

    >>> normalize_local_url("http://localhost:11434")   # 双栈 + IPv4 可达
    'http://127.0.0.1:11434'
    >>> normalize_local_url("http://example.com:8080")  # 非 localhost，不碰
    'http://example.com:8080'
    """
    if not url:
        return url
    parsed = _split_host_port(url)
    if parsed is None:
        return url
    _prefix, host, port = parsed
    if host.lower() not in _LOOPBACK_HOSTS:
        return url
    eff_port = port if port is not None else default_port

    cache_key = f"{host}:{eff_port}"
    with _LOCK:
        cached = _CACHE.get(cache_key)
    if cached is not None:
        return url.replace(f"//{host}", f"//{cached}", 1)

    # 判定：必须同时解析出回环 IPv4 与回环 IPv6，才认为"双栈会先试 IPv6"
    try:
        infos = socket.getaddrinfo(host, eff_port, type=socket.SOCK_STREAM)
    except OSError:
        return url
    has_v4 = _has_loopback(infos, socket.AF_INET, want_v6=False)
    has_v6 = _has_loopback(infos, socket.AF_INET6, want_v6=True)
    if not (has_v4 and has_v6):
        # 纯 IPv4 / 纯 IPv6 / 解析失败：原样返回，零风险
        with _LOCK:
            _CACHE[cache_key] = host
        return url

    if eff_port is None:
        # 没有端口信息时无法抽查可达性；双栈 + 无端口 = 默认 80/443，
        # 这种本地服务极少见，保守不动。
        return url
    if not _ipv4_port_reachable("127.0.0.1", eff_port):
        # IPv4 侧没人听：服务可能只在 IPv6 上，不能改
        with _LOCK:
            _CACHE[cache_key] = host
        return url

    logger.debug(
        "本地服务地址规范化：%s:%d 双栈且 IPv4 可达，改用 127.0.0.1（跳过注定失败的 IPv6 尝试）",
        host, eff_port,
    )
    with _LOCK:
        _CACHE[cache_key] = "127.0.0.1"
    return url.replace(f"//{host}", "//127.0.0.1", 1)


def clear_normalize_cache() -> None:
    """清空判定缓存（测试用；生产不需要）。"""
    with _LOCK:
        _CACHE.clear()
