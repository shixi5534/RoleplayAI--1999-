"""VoiceSettings —— 语音域

STT / Edge-TTS / Audio8 TTS / 声音中心 / QQ 语音回复。

—— 字段与注释均为原 config.py 的逐字搬运，不改写 ——
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Literal

from .base import SettingsView, setting_field

__all__ = ["VoiceSettings"]


@dataclass(frozen=True)
class VoiceSettings(SettingsView):
    """设计约束见 docs/refactor-2026/语音-Audio8-专项_v1_2026-11-13.md：

1. 默认 voice_engine='edge' → Audio8 未装时行为与改造前逐字节一致。
2. Audio8 走独立推理服务（OpenAI 兼容 /v1/audio/speech），主进程只做 HTTP
   客户端：本项目 Python 3.13 与 Audio8 所需 3.11 互不污染，也不把 601M
   权重塞进本进程显存。
3. 只监听回环地址（推理服务无鉴权）。

qq_voice_* 归本域而非 ChannelSettings：它们描述「何时出声、用哪个音色」，
渠道只负责把消息交过来。qq_voice_group_enabled 两边都读，语义归属仍是语音。"""

    domain: ClassVar[str] = "voice"

    # ---- 语音（STT / TTS 后端，均为可选回退） ----
    # 默认全部关闭：前端优先用浏览器原生 Web Speech API；
    # 仅当显式开启后，/voice/* 才走后端适配器（faster-whisper / Edge-TTS）。
    stt_backend_enabled: bool = False
    whisper_model: str = "base"  # faster-whisper 模型大小: tiny/base/small/medium/large-v3
    whisper_model_path: str = ""  # 本地模型目录路径（为空则用 faster-whisper 内置下载）
    # STT 识别语言（对应 faster-whisper 的 language 参数）。
    # "" = 自动检测（**默认，推荐**）；"en"/"zh"/"ja"… = 强制该语言。
    #
    # 为什么必须可配、且默认自动（2026-12-09 实测缺陷）：此前 stt.py 里
    # language="zh" 是**写死**的，与 voice_language="en" 的默认配置互相矛盾。
    # 实测喂英文音频（edge-tts 合成，en-US-AriaNeural）返回：
    #   "转写语音识别，译试证。这是一个运输的诗词。这些人都不认识"
    # 改成自动检测后逐字正确（language_probability=0.996）：
    #   "The quick brown fox jumps over the lazy dog. This is a speech recognition test."
    # 根因是 zh 强制 + 中文 initial_prompt 一起把英文音频"翻译"成了近音中文。
    # 默认自动检测，从根上消除"配置语种与实际音频语种不一致"这类矛盾。
    whisper_language: str = ""
    # STT 领域热词引导（initial_prompt）。**必须与识别语种同语种**，
    # 否则小模型会把跨语种 prompt 当成"要输出该语言"的强指令（见上）。
    # 默认空 = 不引导（跨语种场景最安全）；确认只用单语种时再填以提升专名识别。
    whisper_initial_prompt: str = ""
    tts_backend_enabled: bool = False
    # Edge-TTS 兜底音色，必须与 voice_language 默认值同语种（详见 docs/voice-desktop/）
    edge_tts_default_voice: str = "en-US-AriaNeural"
    tts_default_format: str = setting_field("mp3", deprecated='零读者：src 与 scripts 均无读者：格式实际由 voice_audio8_response_format 决定')
    # 语音后端调用超时（秒）
    voice_request_timeout: float = setting_field(30.0, gt=0.0, deprecated='零读者：src 无读者（仅 tests/test_config.py 借它验证越界拒绝），实际超时用 voice_audio8_timeout')

    # ---- 声音中心 / Audio8 TTS（Phase 1 起生效；全部有安全默认值，零回归） ----
    # 设计约束（与 docs/voice-desktop/voice/AUDIO8_声音中心.md 对齐）：
    # 1. 默认 "edge"：Audio8 服务未安装时行为与改造前逐字节一致，`/voice/tts` 不变。
    #    装上 Audio8 后把 ROLEPLAY_VOICE_ENGINE 改成 auto/audio8 才真正切换。
    # 2. Audio8 走**独立推理服务**（官方 SGLang Omni 适配器暴露 OpenAI 兼容
    #    /v1/audio/speech），主进程只做 HTTP 客户端：主项目 Python 3.13 与
    #    Audio8 所需 3.11 环境互不污染，也不把 601M 模型权重塞进本进程显存。
    # 3. 只监听回环地址。不要把 base_url 指向 0.0.0.0/公网：推理服务无鉴权。
    voice_engine: Literal["edge", "audio8", "auto"] = "edge"
    # 主用语言：英文为主线（Audio8 英文克隆是主要用途），中文为兼容能力。
    # 注意：这一项只决定"用哪套音色/参考音频"，**绝不翻译文本**——
    # 传入什么文字就念什么文字，语言切换是独立功能。
    voice_language: Literal["en", "zh"] = "en"
    # **合成**（TTS）允许使用的语言（逗号分隔，按优先级排列；默认只有 "en"）。
    #
    # 这是一个**收窄**开关，不是选择开关：voice_language 必须落在允许集合里，
    # 否则回落到集合里的第一个。它的存在是为了只暴露一套合成语言时不必去改
    # profiles / 前端面板里散落的写死判断，那些地方统一问这一个来源，
    # 否则一定会出现"面板还能选中文、但选了报错"这类半生效状态。
    #
    # 它只影响合成。**不影响**：
    #   - 角色回复的文字语言（那是人设/模型的事，见 post_history_instructions）
    #   - 游戏原声（frontend/assets/voice/ 里的真人切片）：原声能播几种就几种，
    #     由 manifest 实际内容决定。早先这里被顺手用来过滤原声库，结果把
    #     桌面宠物/QQ 的中英配音切换一起关掉了——"合成只出英文"和
    #     "不许听中文原声"是两件事，别再合并。
    voice_languages_allowed: str = "en"
    # 声音方案预设（面板"多方案"下拉）：
    #   audio8_clone   A 英文 Audio8 克隆（推荐主线）
    #   clip_first     B 角色原声优先，缺口用 Audio8 补齐
    #   audio8_preset  C 纯 Audio8 通用预设音色（无参考音频）
    #   edge_light     D Edge 轻量（免 GPU 回退）
    #   clip_only      E 仅原声 / 静音（不合成新语音）
    voice_plan: Literal[
        "audio8_clone", "clip_first", "audio8_preset", "edge_light", "clip_only"
    ] = "audio8_clone"
    # Audio8 合成失败时是否自动回退 Edge TTS（保证"一定有声音"）。
    # 关掉它的唯一理由是排查音色串味：回退会让英文回复突然变成 Edge 音色。
    voice_fallback_edge: bool = True

    # ---- Audio8 推理服务连接 ----
    # 默认**留空**：留空表示"本机没有可用的 Audio8 服务"，`available()` 即为假，
    # 一切能力查询/回退判断都据此走 Edge，行为与改造前完全一致。
    # 填成 http://127.0.0.1:9880 之类的地址才算真正接入（不要把回环写成 0.0.0.0，
    # 推理服务无鉴权，暴露到局域网等于把"读本机文件 + 用别人声纹合成"开放出去）。
    voice_audio8_base_url: str = ""
    voice_audio8_api_key: str = ""  # 回环地址通常留空；留空则不发送 Authorization
    voice_audio8_model: str = "Audio8-TTS-Realistic-0.6b"
    # 合成超时：0.6B 模型 + 44.1kHz codec 在 6GB 显存上首句可能 10~30s，
    # 给足 120s；超时按失败处理并（可选）回退 Edge。
    voice_audio8_timeout: float = setting_field(120.0, gt=0.0)
    voice_audio8_response_format: str = "wav"
    # OpenAI 兼容 /v1/audio/speech 只规定了 input/model/voice/response_format/speed，
    # 零样本克隆需要的参考音频字段各家本地服务命名不一（ref_audio_path /
    # ref_audio / speaker_wav ...）。因此这里用**可配置字段映射**，而不是在代码里
    # 猜死一个名字：键=本项目的规范参数名，值=服务端真实字段名。
    # 例：ROLEPLAY_VOICE_AUDIO8_PARAM_MAP={"ref_audio":"ref_audio_path","ref_text":"prompt_text"}
    voice_audio8_param_map: str = ""
    # 参考音频传给服务端的形式：path（本机绝对路径，服务与本进程同机时最省事）
    # 或 base64（跨机部署 / 服务端无共享文件系统时用）。
    voice_audio8_ref_mode: Literal["path", "base64"] = "path"
    # 引擎真实支持的参数白名单（JSON 数组字符串）。面板"合成参数"页**只渲染这里
    # 出现的参数**——宁可不显示，也不做假滑块。留空 = 只有 speed/language。
    # 例：ROLEPLAY_VOICE_AUDIO8_SUPPORTED_PARAMS=["speed","temperature","seed"]
    voice_audio8_supported_params: str = '["speed"]'
    # 6GB 显存（RTX 4050 Laptop 实测 6141MiB）下 0.6B 模型只能跑单 worker，
    # 并发请求必须串行排队，否则直接 OOM。上限 >1 仅在大显存机器上才有意义。
    voice_audio8_max_concurrency: int = setting_field(1, ge=1, le=8)
    voice_audio8_queue_timeout: float = setting_field(180.0, gt=0.0)

    # ---- Audio8 推理服务生命周期（可选托管；默认不托管，由用户自己起） ----
    # 托管时主进程只负责 spawn 子进程与健康检查，不 import 任何 Audio8 代码。
    voice_audio8_autostart: bool = False
    voice_audio8_command: str = ""  # 启动命令（含独立 Python 3.11 解释器路径）
    voice_audio8_workdir: str = ""  # 命令工作目录（通常是 Audio8 仓库根）
    voice_audio8_health_path: str = "/health"

    # ---- 声音中心数据目录（均不入库：见 .gitignore） ----
    # 空 = 按仓库布局自动定位 data/voice/{profiles,references,cache}
    voice_data_dir: str = ""
    # 音色克隆参考音频限制：过短学不出音色，过长（>60s）拖慢推理且收益递减。
    voice_ref_min_sec: float = setting_field(3.0, gt=0.0)
    voice_ref_max_sec: float = setting_field(60.0, gt=0.0)
    voice_ref_max_bytes: int = setting_field(25 * 1024 * 1024, gt=0)
    # 合成结果磁盘缓存上限（按宿主文件系统计；超限按最久未用淘汰）
    voice_cache_max_bytes: int = setting_field(512 * 1024 * 1024, gt=0)

    # ---- 合成调度 / 切句（这两个开关此前只有域内默认值，改 .env 完全无效 → 现补上） ----
    # 排队深度上限：槽位已满且排队已达此数时**立刻**拒绝（HTTP 429），
    # 而不是让请求静默等 voice_audio8_queue_timeout（默认 180s）——那会表现为"界面卡死"。
    # 默认 8 的理由：单卡串行时一次推理约 5~15s，8 条即 1~2 分钟的积压，
    # 再深的排队没有用户真的会等；上限 64 是防手滑写成 10000 把内存当队列。
    # 特别注意 0 是**合法值**，语义是"不排队"（第二次连点立刻被拒，第一次仍能执行），
    # 所以下限是 0 而不是 1：把它钳到 1 就等于又一次"看起来可配、实际不可配"。
    voice_queue_max_depth: int = setting_field(8, ge=0, le=64)
    # 句子级切分：默认关。它是「首音频（TTFA）提前」的优化，代价是总时长略增
    # （逐句 N 次 POST 的固定开销）。必须由基线数字证明是正收益才打开；
    # 关掉时与"整段一次合成"逐字节等价，因此默认必须是 False。
    voice_segment_by_sentence: bool = False

    # ---- QQ 语音回复（情感命中时以角色原声切片回复；默认全关，零回归） ----
    # 详见 docs/qq/QQ语音回复方案.md。P0 仅原声切片链路；TTS 兜底 / 随机概率 /
    # 文本净化 / 启动自检为 P1，对应配置项随实现一并加入。
    qq_voice_enabled: bool = False  # 总开关（!voice on/off 可按会话覆盖）
    qq_voice_lang: Literal["zh", "en"] = "zh"  # 全局默认配音（!lang zh/en 可按会话覆盖）
    qq_voice_clip_manifest: str = ""  # 切片 manifest 路径；空=自动定位 frontend/assets/voice/wu_ming_zhe/
    # 情感触发阈值。注意 score 口径随检测来源不同（LLM/分类器为置信分，关键词层为
    # 权重累加且单命中仅 0.3~0.5）——keyword 来源的真实命中在 voice_reply 中视为已达标。
    qq_voice_emotion_threshold: float = setting_field(0.6, ge=0.0, le=1.0)
    qq_voice_cooldown_sec: float = setting_field(60.0, ge=0.0)  # 同一会话两次语音的最小间隔
    # QQ 语音普通用户上限 60s；切片库实测最长 62.6s，故放宽到 65 兜住全部官方切片
    qq_voice_max_sec: float = setting_field(65.0, ge=1.0)
    qq_voice_group_enabled: bool = False  # 群聊是否允许自动出声（防扰群，默认关）
    qq_voice_tts_voice_en: str = "en-US-AriaNeural"  # 英文 TTS 音色（P1 兜底链路用，P0 预留）
