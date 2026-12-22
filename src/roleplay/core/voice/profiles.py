"""声音档案 / 音色克隆参考音频 / 角色绑定 的持久化。

三类数据，都是**纯文件**（与仓库既有 CharacterStore / SessionMemory 风格一致，
不引入数据库）：

1. 声音档案 voice profile（`data/voice/profiles/<id>.json`）
   —— "一套可复用的配音设定"：引擎、语言、音色名、参考音频、参数默认值。
   角色通过 profile_id 引用它，改一次档案所有绑定角色一起变（这正是"统一管理"
   的意义）；需要单角色微调时用绑定层的覆盖参数。

2. 克隆参考音频 reference（`data/voice/references/<id>.<ext>` + `<id>.json`）
   —— 用户上传的原始人声。**不入库**（.gitignore 已排除 data/*）：这是用户声纹，
   属于个人敏感数据，不该跟着仓库走。json 里记来源、授权确认、时长、摘要。

3. 角色绑定 binding（`data/voice/bindings/<character_id>.json`）
   —— 角色 → 档案 + 本次覆盖参数。

目录可用 ROLEPLAY_VOICE_DATA_DIR 覆盖，默认按仓库布局定位 data/voice。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from ...config import Settings, get_settings

logger = logging.getLogger(__name__)

# 允许的参考音频扩展名（都是主流容器；服务端一般能解码）
_ALLOWED_REF_SUFFIXES = frozenset(
    {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".webm"}
)

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 后端认识的全部语音语言。**这是全集上限**，不是"当前启用"——
# 当前启用哪些由 Settings.voice_languages_allowed 收窄（见 allowed_languages）。
_ALL_LANGUAGES = ("en", "zh")


def allowed_languages(settings: Settings | None = None) -> tuple[str, ...]:
    """**合成**（TTS）允许使用的语言，按配置里的顺序（第一个是默认）。

    只管"合成时用哪套音色/参考音频"。角色回复的文字语言不受影响。

    明确**不**管游戏原声（`frontend/assets/voice/` 里那些真人切片）：
    原声是已经录好的素材，能播几种就播几种，没有"合成语言"这回事。
    早先这里被顺手用来过滤原声库，结果把桌面宠物的中英配音切换一起关掉了——
    用户要的是"合成只出英文"，不是"不许听中文原声"。两件事必须分开。
    """
    s = settings or get_settings()
    raw = str(getattr(s, "voice_languages_allowed", "en") or "")
    picked = [
        part.strip().lower()
        for part in raw.split(",")
        if part.strip() and part.strip().lower() in _ALL_LANGUAGES
    ]
    # 空配置或全写错时退回 "en"：宁可少一种语言，也不要一个都念不出来。
    return tuple(dict.fromkeys(picked)) or ("en",)


def narrow_language(lang: str, settings: Settings | None = None) -> str:
    """把请求的语言收窄到允许集合里；不在集合内则取集合第一个。"""
    want = (lang or "").strip().lower()
    allowed = allowed_languages(settings)
    return want if want in allowed else allowed[0]



def default_voice_data_dir(settings: Settings | None = None) -> Path:
    """定位声音中心数据根目录。

    仓库布局锚点：本文件位于 <repo>/src/roleplay/core/voice/，故 <repo>=parents[4]
    （与 clip_store.default_manifest_path、main.py 的 frontend_dir 同一约定）。
    """
    s = settings or get_settings()
    override = (getattr(s, "voice_data_dir", "") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[4] / "data" / "voice"


def _ensure_dir(p: Path) -> None:
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("声音中心：目录创建失败 %s：%s", p, exc)


def _write_json_atomic(path: Path, data: dict) -> None:
    """原子写：先写临时文件再 replace，避免中断留下半个 JSON。"""
    _ensure_dir(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _safe_id(value: str, *, fallback: str = "") -> str:
    """ID 白名单校验：只允许 [A-Za-z0-9_-]，防路径穿越（../../etc/passwd）。"""
    v = (value or "").strip()
    if _ID_RE.fullmatch(v):
        return v
    if fallback:
        return fallback
    raise ValueError(f"非法 ID：{value!r}（只允许字母/数字/下划线/连字符，1~64 字符）")


# ───────────────────────── 数据模型 ─────────────────────────

# 档案/绑定里允许出现的参数键（超出的一律丢弃，防脏数据扩散到合成请求）
_KNOWN_PARAM_KEYS = frozenset(
    {
        "speed",
        "pitch_hz",
        "volume",
        "temperature",
        "top_p",
        "top_k",
        "repetition_penalty",
        "seed",
        "max_new_tokens",
        "cfg_scale",
    }
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def normalize_params(raw: dict[str, Any] | None) -> dict[str, Any]:
    """参数清洗：只保留已知键 + 值域约束。

    为什么在这里做而不是信任调用方：面板/脚本/API 三个入口都能写这套参数，
    一处漏校验就会在合成时把温度当 top_k 传下去（形式正确但语义错乱）。
    """
    out: dict[str, Any] = {}
    for key, value in (raw or {}).items():
        k = str(key)
        if k not in _KNOWN_PARAM_KEYS or value is None:
            continue
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            v = float(value)
            if k == "speed":
                out[k] = round(_clamp(v, 0.5, 2.0), 3)
            elif k == "pitch_hz":
                out[k] = round(_clamp(v, -50.0, 50.0), 1)
            elif k == "volume":
                out[k] = round(_clamp(v, 0.0, 1.0), 3)
            elif k == "temperature":
                out[k] = round(_clamp(v, 0.0, 2.0), 3)
            elif k == "top_p":
                out[k] = round(_clamp(v, 0.0, 1.0), 3)
            elif k in ("top_k", "max_new_tokens"):
                out[k] = int(_clamp(v, 0, 100000))
            elif k == "cfg_scale":
                out[k] = round(_clamp(v, 0.0, 20.0), 3)
            elif k == "repetition_penalty":
                out[k] = round(_clamp(v, 0.5, 4.0), 3)
            elif k == "seed":
                out[k] = int(_clamp(v, -1, 2**31 - 1))
        elif isinstance(value, str) and k == "seed":
            parsed = _parse_int_literal(value)
            if parsed is not None:
                out[k] = parsed
    return out


#: 能被 `int()` 安全解析的十进制字面量（可带前导 `+`/`-`）。
#:
#: ⚠️ **为什么不能直接用 `str.isdigit()`**（2026-12-08 性质测试抓到的真 bug）：
#: `isdigit()` 对**上标/下标数字**和部分 `Numeric_Type=Digit` 字符返回 True，
#: 而 `int()` 拒绝它们：
#:
#:     >>> "¹".isdigit(), int("¹")
#:     (True, ValueError: invalid literal for int() with base 10: '¹')
#:
#: 于是 `normalize_params({"seed": "¹"})` 会抛 `ValueError` —— 而本函数的契约是
#: 「任意脏 dict 进来，清洗后出去，**不抛异常**」（面板/脚本/API 三个入口都写这套
#: 参数，任何一处抛异常都会让语音合成整条链路失败）。
#:
#: **不能简单改成 `[0-9]+`**：`int()` 其实接受全角数字（`int("１２") == 12`）
#: 与阿拉伯-印度数字（`int("٠") == 0`），收紧成正则会**悄悄丢掉**这些历史可用的
#: 输入（行为回归）。正确做法是「先试 `int()`，失败就当非数字」——
#: 以 `int()` 的实际能力为唯一判据，不做任何假设。
def _parse_int_literal(value: str) -> int | None:
    """把字符串解析成 int；**不可解析时返回 None 而不是抛异常**。

    以 `int()` 为唯一真值来源：`isdigit()` 与 `int()` 接受集合不同
    （`"¹".isdigit() is True` 但 `int("¹")` 抛），必须直接用后者判定。
    """
    try:
        return int(value.strip())
    except (ValueError, TypeError):
        return None


class VoiceProfileStore:
    """声音档案 + 参考音频 + 角色绑定的统一读写入口。

    线程安全：所有写操作走同一把 RLock。读操作不做缓存（单文件 JSON 才几百字节，
    磁盘/页缓存足够快），避免"改了档案但面板还显示旧值"这类缓存不一致问题。
    """

    def __init__(self, root: str | Path | None = None, settings: Settings | None = None) -> None:
        s = settings or get_settings()
        self.settings = s
        self.root = Path(root) if root else default_voice_data_dir(s)
        self.profiles_dir = self.root / "profiles"
        self.references_dir = self.root / "references"
        self.bindings_dir = self.root / "bindings"
        self.cache_dir = self.root / "cache"
        for d in (self.profiles_dir, self.references_dir, self.bindings_dir, self.cache_dir):
            _ensure_dir(d)
        self._lock = threading.RLock()

    # ── 声音档案 ──
    def list_profiles(self) -> list[dict]:
        items: list[dict] = []
        try:
            files = sorted(self.profiles_dir.glob("*.json"))
        except OSError:
            return []
        for f in files:
            data = _read_json(f)
            if data and data.get("id"):
                items.append(data)
        items.sort(key=lambda d: (d.get("created_at") or 0, d.get("name") or ""))
        return items

    def get_profile(self, profile_id: str) -> dict | None:
        try:
            pid = _safe_id(profile_id)
        except ValueError:
            return None
        return _read_json(self.profiles_dir / f"{pid}.json")

    def save_profile(self, payload: dict) -> dict:
        """新建或更新档案。id 为空则自动生成。"""
        now = time.time()
        raw_id = str(payload.get("id") or "").strip()
        pid = _safe_id(raw_id) if raw_id else _new_id("p")
        existing = _read_json(self.profiles_dir / f"{pid}.json") or {}

        name = str(payload.get("name") or existing.get("name") or "").strip()
        if not name:
            raise ValueError("档案名称不能为空")
        engine = str(payload.get("engine") or existing.get("engine") or "audio8").strip()
        if engine not in ("audio8", "edge"):
            raise ValueError(f"不支持的引擎：{engine}")
        language = str(payload.get("language") or existing.get("language") or "en").strip()
        allowed = allowed_languages(self.settings)
        if language not in allowed:
            # 收窄后仍收到别的语言（旧档案、旧前端缓存、手工改 JSON）：
            # 直接归到允许集合的默认语言，而不是报错挡住保存——
            # 用户改的是档案名/参数，不该因为一个历史语言值整单失败。
            fallback = allowed[0]
            logger.info(
                "声音档案 %s 的语言 %r 不在允许集合 %s 内，改用 %r",
                pid,
                language,
                allowed,
                fallback,
            )
            language = fallback

        reference_id = payload.get("reference_id", existing.get("reference_id", ""))
        reference_id = str(reference_id or "").strip()
        if reference_id:
            reference_id = _safe_id(reference_id)
            # 引用了不存在的参考音频 → 拒绝保存。否则合成时才发现，
            # 表现为"克隆没效果"，比直接报错难排查得多。
            if self.get_reference_meta(reference_id) is None:
                raise ValueError(f"参考音频不存在：{reference_id}")

        record = {
            "id": pid,
            "name": name,
            "engine": engine,
            "language": language,
            "voice_id": str(payload.get("voice_id", existing.get("voice_id", "")) or "").strip(),
            "reference_id": reference_id,
            "reference_text": str(
                payload.get("reference_text", existing.get("reference_text", "")) or ""
            ).strip(),
            "params": normalize_params(
                payload.get("params") if "params" in payload else existing.get("params")
            ),
            "description": str(
                payload.get("description", existing.get("description", "")) or ""
            ).strip(),
            "created_at": existing.get("created_at") or now,
            "updated_at": now,
        }
        with self._lock:
            _write_json_atomic(self.profiles_dir / f"{pid}.json", record)
        return record

    def delete_profile(self, profile_id: str) -> bool:
        try:
            pid = _safe_id(profile_id)
        except ValueError:
            return False
        with self._lock:
            target = self.profiles_dir / f"{pid}.json"
            if not target.is_file():
                return False
            try:
                target.unlink()
            except OSError as exc:
                logger.warning("删除档案 %s 失败：%s", pid, exc)
                return False
            # 连带清理指向它的绑定，避免留下悬空引用
            for b in self.list_bindings():
                if b.get("profile_id") == pid:
                    self.clear_binding(b.get("character_id", ""))
        return True

    # ── 参考音频 ──
    def reference_audio_path(self, reference_id: str) -> Path | None:
        """返回参考音频的实际路径（按 meta 里记录的原始后缀）。"""
        meta = self.get_reference_meta(reference_id)
        if not meta:
            return None
        file_name = str(meta.get("file") or "")
        if not file_name:
            return None
        p = self.references_dir / file_name
        return p if p.is_file() else None

    def get_reference_meta(self, reference_id: str) -> dict | None:
        try:
            rid = _safe_id(reference_id)
        except ValueError:
            return None
        return _read_json(self.references_dir / f"{rid}.json")

    def list_references(self) -> list[dict]:
        items: list[dict] = []
        try:
            files = sorted(self.references_dir.glob("*.json"))
        except OSError:
            return []
        for f in files:
            data = _read_json(f)
            if not data or not data.get("id"):
                continue
            # 音频文件被手工删掉时标记出来，面板可提示"文件缺失"
            audio = self.references_dir / str(data.get("file") or "")
            data["file_exists"] = bool(data.get("file")) and audio.is_file()
            items.append(data)
        items.sort(key=lambda d: (d.get("created_at") or 0), reverse=True)
        return items

    def save_reference(
        self,
        *,
        name: str,
        data: bytes,
        original_filename: str,
        duration_sec: float,
        consent_confirmed: bool,
        consent_note: str = "",
        language: str = "en",
    ) -> dict:
        """保存一条克隆参考音频。

        授权确认是**硬门槛**：这里拒绝保存未确认的音频，而不是只在 UI 上提示。
        克隆他人声音需要本人同意，这条约束不能只活在前端。
        """
        if not consent_confirmed:
            raise ValueError("必须确认已获得声音本人的使用授权")
        if not data:
            raise ValueError("参考音频为空")
        max_bytes = int(getattr(self.settings, "voice_ref_max_bytes", 25 * 1024 * 1024))
        if len(data) > max_bytes:
            raise ValueError(f"参考音频过大（上限 {max_bytes // (1024 * 1024)}MB）")
        suffix = Path(original_filename or "").suffix.lower()
        if suffix not in _ALLOWED_REF_SUFFIXES:
            raise ValueError(
                f"不支持的音频格式 {suffix or '(无后缀)'}；"
                f"支持：{', '.join(sorted(_ALLOWED_REF_SUFFIXES))}"
            )
        min_sec = float(getattr(self.settings, "voice_ref_min_sec", 3.0))
        max_sec = float(getattr(self.settings, "voice_ref_max_sec", 60.0))
        if duration_sec and duration_sec < min_sec:
            raise ValueError(f"参考音频过短（{duration_sec:.1f}s，至少 {min_sec:.0f}s）")
        if duration_sec and duration_sec > max_sec:
            raise ValueError(f"参考音频过长（{duration_sec:.1f}s，上限 {max_sec:.0f}s）")

        rid = _new_id("r")
        file_name = f"{rid}{suffix}"
        meta = {
            "id": rid,
            "name": (name or "").strip() or "未命名参考音频",
            "file": file_name,
            "original_filename": str(original_filename or ""),
            "bytes": len(data),
            # 内容摘要：缓存键要用它，保证"换了参考音频不会复用旧缓存"
            "sha256": hashlib.sha256(data).hexdigest(),
            "duration_sec": round(float(duration_sec or 0.0), 2),
            # 参考音频语言同样收窄到允许集合：克隆时这条素材要跟着档案的语言走，
            # 两边不一致会让"我明明传的是英文素材"变成谜题。
            "language": narrow_language(language, self.settings),
            "consent_confirmed": True,
            "consent_note": (consent_note or "").strip(),
            "created_at": time.time(),
        }
        with self._lock:
            _ensure_dir(self.references_dir)
            (self.references_dir / file_name).write_bytes(data)
            _write_json_atomic(self.references_dir / f"{rid}.json", meta)
        return meta

    def delete_reference(self, reference_id: str) -> bool:
        try:
            rid = _safe_id(reference_id)
        except ValueError:
            return False
        meta = self.get_reference_meta(rid)
        with self._lock:
            removed = False
            meta_path = self.references_dir / f"{rid}.json"
            if meta_path.is_file():
                try:
                    meta_path.unlink()
                    removed = True
                except OSError:
                    return False
            if meta and meta.get("file"):
                audio = self.references_dir / str(meta["file"])
                try:
                    if audio.is_file():
                        audio.unlink()
                except OSError:
                    pass
            return removed

    # ── 角色绑定 ──
    def get_binding(self, character_id: str) -> dict | None:
        try:
            cid = _safe_id(character_id)
        except ValueError:
            return None
        return _read_json(self.bindings_dir / f"{cid}.json")

    def list_bindings(self) -> list[dict]:
        items: list[dict] = []
        try:
            files = sorted(self.bindings_dir.glob("*.json"))
        except OSError:
            return []
        for f in files:
            data = _read_json(f)
            if data and data.get("character_id"):
                items.append(data)
        return items

    def save_binding(
        self,
        character_id: str,
        *,
        profile_id: str = "",
        overrides: dict | None = None,
        clip_lang: str = "",
        use_clip_first: bool | None = None,
    ) -> dict:
        """写入角色绑定。profile_id 为空表示解绑（回到全局方案）。"""
        cid = _safe_id(character_id)
        pid = str(profile_id or "").strip()
        if pid:
            pid = _safe_id(pid)
            if self.get_profile(pid) is None:
                raise ValueError(f"声音档案不存在：{pid}")
        record = {
            "character_id": cid,
            "profile_id": pid,
            "overrides": normalize_params(overrides),
            "clip_lang": clip_lang if clip_lang in ("zh", "en") else "",
            "use_clip_first": use_clip_first,
            "updated_at": time.time(),
        }
        with self._lock:
            _write_json_atomic(self.bindings_dir / f"{cid}.json", record)
        return record

    def clear_binding(self, character_id: str) -> bool:
        try:
            cid = _safe_id(character_id)
        except ValueError:
            return False
        with self._lock:
            target = self.bindings_dir / f"{cid}.json"
            if not target.is_file():
                return False
            try:
                target.unlink()
                return True
            except OSError:
                return False


def _new_id(prefix: str) -> str:
    """生成短 ID：时间戳(36进制) + 4 位随机，可读且够用（单机场景无碰撞风险）。"""
    import secrets

    ts = format(int(time.time() * 1000), "x")
    return f"{prefix}{ts}{secrets.token_hex(2)}"
