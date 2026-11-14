"""磁盘音频缓存：从 `service.py` 抽出的 5 个缓存方法（约 150 行）。

为什么单独成文件：
缓存本身与"引擎路由 / 参数合并 / 队列调度"没有关系，它是**按内容寻址的文件存储**。
混在 VoiceService 里导致这个类有 29 个方法、780 行，任何一处改动都要读完整文件。

缓存键的设计（最容易出错的一处）：
键必须包含 **模型身份 + 参考音频内容摘要 + 全部生效参数 + 文本**。
漏掉模型身份 → 换模型后仍命中旧音频，表现为「升级后还是老声音」，极难排查。
漏掉参考音频摘要 → 换了克隆素材仍播旧声音，表现为「克隆没生效」。
这两类 bug 的共同点是**没有任何报错**，只能靠键设计提前防住。

淘汰策略是 LRU 而不是 FIFO：`get` 时会 touch 文件更新 mtime，
按 mtime 从旧到新淘汰。不 touch 会把热数据（反复播放的那几句）淘汰掉。
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any, Protocol

from .engine import SynthRequest, SynthResult, VoiceEngineError
from .router import ENGINE_EDGE

logger = logging.getLogger(__name__)


class _ParamsView(Protocol):
    """缓存只依赖参数视图的这几个字段（`EffectiveParams` 满足它）。

    用 Protocol 而不是 import `EffectiveParams`：`EffectiveParams` 属于 service 层，
    缓存反过去依赖它会让"缓存"和"服务"互相 import。
    """

    engine: str
    language: str
    voice_id: str
    speed: float
    pitch_hz: float
    volume: float
    reference_id: str
    reference_path: str
    extra: dict[str, Any]

    def cache_fingerprint(self) -> dict[str, Any]: ...


def voice_label(params: _ParamsView, audio8_model: str, edge_default_voice) -> str:
    """这条声音「是谁」——面板靠它显示克隆还是默认音色。

    与 Audio8Engine.synthesize() 里的标记保持一致，但这里是纯函数：
    缓存命中时引擎不会被执行，仍要能报出同样的标签。
    早先缓存命中硬写 engine="cache" / voice_id=""，面板对重复播放的句子就显示不出
    用的是克隆还是默认音色，看起来像「绑定失效了」。
    """
    if params.voice_id:
        return params.voice_id
    if params.reference_path:
        return "(zero-shot clone)"
    if params.engine == ENGINE_EDGE:
        # edge_default_voice(language) 由调用方提供：默认音色表来自配置，
        # 缓存层不去读 Settings。
        return edge_default_voice(params.language) or ""
    return "(default)"


class SynthesisCache:
    """磁盘音频缓存（按内容寻址 + LRU 淘汰）。"""

    _EXT_BY_MEDIA = {
        "audio/mpeg": ".mp3",
        "audio/wav": ".wav",
        "audio/ogg": ".ogg",
        "audio/flac": ".flac",
    }
    _MEDIA_BY_EXT = {v: k for k, v in _EXT_BY_MEDIA.items()}

    def __init__(
        self,
        *,
        cache_dir: Path,
        max_bytes: int,
        model_identity: dict[str, str],
        reference_digest,
        voice_label_fn,
        enabled: bool = True,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_bytes = int(max_bytes)
        # 模型身份四元组（引擎/模型名/输出格式/参数映射）：任何一项变化都必须换键。
        self.model_identity = dict(model_identity)
        # reference_digest(params) → 参考音频内容摘要（元数据 sha256，缺失时退化为路径+大小）
        self._reference_digest = reference_digest
        # voice_label_fn(params) → 「谁的声音」，供缓存命中时重建溯源信息
        self._voice_label = voice_label_fn
        self.enabled = enabled
        self._index: dict[str, Path] = {}
        self._bytes = 0
        self.load_index()

    # ── 键 ──
    def key(self, req: SynthRequest, params: _ParamsView) -> str:
        """缓存键：模型身份 + 参考音频摘要 + 全部生效参数 + 文本。"""
        blob = repr(
            {
                "model": "|".join(
                    [
                        str(params.engine),
                        str(self.model_identity.get("model", "")),
                        str(self.model_identity.get("response_format", "")),
                        # 参数映射会改变服务端行为（同一声音用不同字段可能落到不同分支）
                        str(self.model_identity.get("param_map", "")),
                    ]
                ),
                "params": params.cache_fingerprint(),
                "ref": self._reference_digest(params) if req.reference_path else "",
                "text": req.text,
            }
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def path_for(self, key: str, media_type: str) -> Path:
        return self.cache_dir / f"{key}{self._EXT_BY_MEDIA.get(media_type, '.bin')}"

    # ── 索引 ──
    def load_index(self) -> None:
        """启动时扫一遍缓存目录，重建索引与容量统计。

        只索引文件不校验内容：缓存是可丢的（丢了就重新合成），校验成本不值得。
        """
        self._index.clear()
        self._bytes = 0
        try:
            files = list(self.cache_dir.glob("*"))
        except OSError:
            return
        total = 0
        for f in files:
            if not f.is_file() or f.suffix == ".tmp":
                continue
            try:
                size = f.stat().st_size
            except OSError:
                continue
            self._index[f.stem] = f
            total += size
        self._bytes = total

    # ── 读 / 写 ──
    def get(self, key: str, params: _ParamsView) -> SynthResult | None:
        if not self.enabled:
            return None
        path = self._index.get(key)
        if path is None:
            return None
        try:
            audio = path.read_bytes()
            # 顺手更新 mtime：LRU 淘汰依据（不 touch 会退化成 FIFO，把热数据淘汰掉）
            path.touch()
        except OSError:
            self._index.pop(key, None)
            return None
        if not audio:
            return None
        media_type = self._MEDIA_BY_EXT.get(path.suffix, "application/octet-stream")
        # 溯源信息不能因为走了缓存就丢掉：缓存键里本来就含引擎/档案/参考音频摘要，
        # 所以按当前 params 重建出来的「谁的声音」与当初合成时是同一份。
        return SynthResult(
            audio=audio,
            media_type=media_type,
            engine=params.engine,
            voice_id=self._voice_label(params),
            params={
                "speed": params.speed,
                "pitch_hz": params.pitch_hz,
                "volume": params.volume,
                "language": params.language,
                "reference": bool(params.reference_path),
                "cached": True,
            },
            elapsed_ms=0,
        )

    def put(self, key: str, result: SynthResult) -> None:
        if not self.enabled:
            return
        path = self.path_for(key, result.media_type)
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(result.audio)
            tmp.replace(path)
        except OSError as exc:
            logger.debug("声音中心：缓存写入失败（忽略）：%s", exc)
            return
        self._index[key] = path
        self._bytes += len(result.audio)
        self.evict_if_needed()

    # ── 淘汰 ──
    def evict_if_needed(self) -> None:
        if self._bytes <= self.max_bytes:
            return
        # 按 mtime 从旧到新淘汰（get 会 touch，所以这是 LRU 而非 FIFO）
        entries: list[tuple[float, str, Path]] = []
        for key, path in self._index.items():
            try:
                entries.append((path.stat().st_mtime, key, path))
            except OSError:
                self._index.pop(key, None)
        entries.sort()
        for _, key, path in entries:
            if self._bytes <= self.max_bytes:
                break
            try:
                size = path.stat().st_size
                path.unlink()
                self._bytes -= size
            except OSError:
                pass
            self._index.pop(key, None)

    # ── 统计 / 清理 ──
    def stats(self) -> dict[str, Any]:
        return {
            "entries": len(self._index),
            "bytes": self._bytes,
            "limit_bytes": self.max_bytes,
            "dir": str(self.cache_dir),
        }

    def clear(self) -> int:
        """清空磁盘缓存，返回删除条数。"""
        removed = 0
        for key, path in list(self._index.items()):
            try:
                if path.is_file():
                    path.unlink()
                    removed += 1
            except OSError:
                pass
            self._index.pop(key, None)
        self._bytes = 0
        return removed


def reference_digest_from(profiles, params: _ParamsView) -> str:
    """参考音频内容摘要：优先用上传时记录的 sha256，否则退化为路径+文件大小。

    退化分支是必要的：手工放进 references/ 的文件没有 meta，
    此时仍要能区分"换了素材"，否则换了人声还播旧音频。
    """
    if params.reference_id:
        meta = profiles.get_reference_meta(params.reference_id)
        if meta and meta.get("sha256"):
            return str(meta["sha256"])
    try:
        st = Path(params.reference_path).stat()
        return f"{params.reference_path}:{st.st_size}"
    except OSError:
        return params.reference_path


__all__ = [
    "SynthesisCache",
    "voice_label",
    "reference_digest_from",
    "VoiceEngineError",
]
