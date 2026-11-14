# Audio8 TTS 接入与「声音中心」

> 面向：要把本地 Audio8-TTS-Realistic-0.6b 接进来当角色配音的人。
> 状态：后端 + 面板已落地（2026-10-31）。**推理服务需要你自己起**，本文给命令和踩坑清单。

---

## 0. 一句话架构

```
浏览器（声音中心面板）
   │  /voice/*  （同源，CSP connect-src 'self'）
   ▼
主程序 FastAPI ── VoiceService（唯一决策点：方案/档案/绑定/参数/缓存/回退）
   │
   ├── EdgeEngine ──► 微软 Edge TTS（免 GPU，需联网）
   └── Audio8Engine ──HTTP──► 本地 Audio8 推理服务（OpenAI 兼容 /v1/audio/speech）
                                 独立 Python 3.11 环境 + 独立显存
```

**为什么 Audio8 是独立进程而不是库调用**：主项目 `.venv` 是 Python 3.13 + `torch+cpu`
（本机实测无 CUDA），而 Audio8 需要 3.10/3.11 + CUDA。同进程混装等于把整个项目的
依赖树拖进 GPU 世界。独立服务还顺带解决了两件事：模型崩溃不带走主程序；主程序重启
不用重新加载 601M 权重。

---

## 1. 起推理服务

### 1.1 模型

- 仓库：<https://github.com/Edge0-AI/Audio8_TTS>
- 权重：<https://huggingface.co/Edge0/Audio8-TTS-Realistic-0.6b>
- 601M 主模型（**不含** 44.1kHz codec），Apache-2.0，23 语言，零样本克隆，2048 上下文

放到 `models/audio8/`（已被 `.gitignore` 排除，权重不入库）。

### 1.2 下载权重

本机 `huggingface.co` 直连不通，用镜像。仓库自带脚本，只下 17 个必要文件
（跳过 `assets/` 与封面图），共约 2.4 GiB：

```powershell
.venv\Scripts\python.exe scripts\audio8\download_model.py models\audio8
```

脚本用标准库而非 `huggingface_hub`：直连不通、且只需一次性落固定文件清单，
这样能直接看到「下了什么、多大、跳过没」。默认走 `hf-mirror.com`，
可用 `HF_ENDPOINT` 换源。已存在的文件按大小比对，一致就跳过。

> 两个文件比想象中大：`codec.pth` 1.35 GB，比主模型 `model.safetensors`（1.20 GB）还大。
> 合计 2.4 GiB，不是「601M 参数」给人的印象。

### 1.3 环境

必须独立环境：主项目 `.venv` 是 Python 3.13 + torch CPU 版，跑不了这个模型。

```powershell
uv venv C:\audio8\.venv --python 3.11
uv pip install --index-url https://download.pytorch.org/whl/cu124 "torch>=2.5.0" "torchaudio>=2.5.0"
uv pip install --python C:\audio8\.venv\Scripts\python.exe `
  "transformers>=4.57.0,<5" "soundfile>=0.12" "safetensors>=0.4" `
  fastapi "uvicorn[standard]"
```

实测装成：torch 2.6.0+cu124 / transformers 4.57.6 / soundfile 0.14.0 / Python 3.11.16。
`torch.cuda.is_available()` 必须为 `True`。

### 1.4 启动

**不用 SGLang Omni。** 官方 README 明确支持纯 Transformers 加载
（`AutoModel.from_pretrained(..., trust_remote_code=True)` + `AutoProcessor`），
SGLang 只是可选的高吞吐 serving 方案，在 Windows 上依赖链很麻烦。
本仓库提供 `scripts/audio8/server.py`：

```powershell
:: 双击也行
scripts\audio8\start.cmd

:: 或手动
C:\audio8\.venv\Scripts\python.exe scripts\audio8\server.py --model-dir models\audio8 --port 9880
```

**为什么必须自己写 server.py，而不是直接调官方 `generate()`**：

官方实现每帧要 1 次 slow 前向 + 10 次 fast 前向，一句话约 1500 次前向。
在本机（RTX 4050 Laptop + Windows WDDM）上，eager 模式 RTF 是 **3~7**，
即 5 秒音频要 20~35 秒——对话根本没法用。瓶颈不是算力：batch 从 1 加到 16，
单样本耗时从 7.53ms 只降到 0.44ms 且总量几乎不变，说明是 kernel launch 固定开销
（每层 1.7ms，而纯 matmul 只要 0.037ms，差 45 倍）。`torch.compile` 在 Windows 上
不可用（缺 triton）。

所以 server.py 把「一帧」（1 slow + 10 fast）整体捕获成 **CUDA Graph**，每帧降到
约 25ms。实测：

| 输入 | 音频时长 | 耗时 | RTF |
|---|---|---|---|
| 12 字符短句 | 0.98s | 1.19s | 1.22 |
| 48 字符 | 4.55s | 2.64s | 0.58 |
| 120 字符 | 8.68s | 4.94s | 0.57 |
| 60 字符 | 5.53s | 3.17s | 0.57 |

短句 RTF 偏高是固定开销（prefill + 首帧），长句稳定在 0.57 左右。
模型加载 2~3 秒，占显存约 1.2 GiB。

启动后确认这两件事：

```powershell
# 1) 健康检查（面板的「端到端自检」第一步就是它）
curl http://127.0.0.1:9880/health

# 2) 真合成一次（/health 活着 ≠ 模型加载成功，必须真跑一条）
curl -X POST http://127.0.0.1:9880/v1/audio/speech `
  -H "Content-Type: application/json" `
  -d '{\"model\":\"Audio8-TTS-Realistic-0.6b\",\"input\":\"Hello.\",\"response_format\":\"wav\"}' `
  --output test.wav
```

> **`/health` 返回 200 但模型没加载好是常见状态**（权重还在从磁盘读、CUDA 上下文
> 初始化失败等）。所以面板的自检是「探测 + 真合成」两步，第二步失败会明确告诉你
> 卡在 `probe` 还是 `synthesize`。

服务只监听回环地址。这不是洁癖：主程序会把**本机文件路径**（克隆参考音频）
放进请求体，而这个服务没有鉴权——绑到 `0.0.0.0` 等于把「读本机文件 + 用别人声纹合成」
开放给同网段。`audio8_process.py` 的回环守卫会拒绝 `0.0.0.0`、`192.168.x.x`，
以及 `127.0.0.1.evil.com` 这类看着像但其实是外部域名的写法。

### 1.5 接进主程序

`.env`：

```dotenv
ROLEPLAY_VOICE_ENGINE=audio8
ROLEPLAY_VOICE_AUDIO8_BASE_URL=http://127.0.0.1:9880
ROLEPLAY_VOICE_AUDIO8_RESPONSE_FORMAT=wav
ROLEPLAY_VOICE_LANGUAGE=en
ROLEPLAY_VOICE_FALLBACK_EDGE=false   # 调试克隆时先关掉
```

或不改 `.env`，直接在面板「合成参数」页改运行时设置（写 `data/voice/runtime.json`，
立即生效、不用重启）。

### 1.6 跟着主程序一起起（可选）

不想每次手动开两个终端，可以让主程序托管拉起推理服务：

```dotenv
ROLEPLAY_VOICE_AUDIO8_AUTOSTART=true
ROLEPLAY_VOICE_AUDIO8_COMMAND=C:\audio8\.venv\Scripts\python.exe scripts\audio8\server.py --model-dir models\audio8
ROLEPLAY_VOICE_AUDIO8_WORKDIR=C:\Users\...\roleplay-ai
```

默认 `false`。**别在没配 `COMMAND` 的情况下打开它**：启动时会告警「未配置启动命令」
然后照常运行（语音走 Edge / 原声），不会崩，但等于白开一个开关。
模型加载 2~3 秒，主程序不会等它 —— 起来后去面板「运行诊断」点「端到端自检」确认。

托管启动失败（显存不够、命令写错）只写 warning 日志，**不影响主程序启动**：
语音是附加能力，不该因为它起不来就让整个应用打不开。

---

## 2. 显存：6GB 卡的真实处境

实测本机：**RTX 4050 Laptop / 6141 MiB / 驱动 581.86**。

| 项 | 实测/量级 | 说明 |
|---|---|---|
| 主模型 | 601M 参数 / 1.20 GB | `model.safetensors` |
| 44.1kHz codec | 1.35 GB | `codec.pth`，比主模型还大 |
| 加载后显存 | **约 1.2 GiB** | 实测 `torch.cuda.max_memory_allocated()` |
| 合成峰值 | 约 2.1 GiB | 含 KV cache 与中间激活 |

结论与约束：

- 本机 6141 MiB 跑起来**空间充足**——这是实测，不是估算。
- `ROLEPLAY_VOICE_AUDIO8_MAX_CONCURRENCY` **必须保持 1**。6GB 卡上并行两条大概率 OOM，
  而且第二条的收益远小于排队成本。
- **不要在 12 秒内期待结果**：RTF 约 0.57，10 秒语音要 6 秒左右。面板的
  「停止排队合成」（`POST /voice/stop`）会把排队中的请求直接放弃，不再白占显存。
- 网格上流传的「INT4 ONNX 只要 1.1–1.2 GiB 内存」是 **Preview 版**的数据，
  Realistic 目前没有官方 ONNX 导出，**不要拿旧数字估算**。实际显存以 `nvidia-smi` 为准
  （本机实测数字见上表）。
- 与 LLM 共卡时先看剩余显存：LLM 常驻 4–5GB 的话，Audio8 仍能挤进去（1.2 GiB + 2.1 峰值），
  但两者同时高峰会紧张。这时用「Edge 轻量」方案（D）最稳。

---

## 3. 五页面板

顶栏「声音中心」按钮（`#btn-voice-center`）→ `frontend/js/voice-center.js`。

### 3.1 角色声音

角色 → 声音档案的绑定，加本次覆盖参数。

- 绑定文件 `data/voice/bindings/<character_id>.json` 是**权威**；
  角色卡上的 `voice_profile_id` 只是镜像（可重建）。两者不一致时以后者为准并就地自愈。
- 旧字段继续兼容：`tts_speed≠1` → `speed`；`tts_volume≠1` → `volume`；
  `tts_pitch≠1` → `pitch_hz ≈ (tts_pitch-1)×50`（**保守近似**，不声称精确等价 ——
  旧字段语义是「倍率」，Edge 的 pitch 是「Hz 偏移」，两者没有唯一换算）。
- 改一次档案，所有绑定它的角色一起变；只想调一个角色就用这里的「本次绑定覆盖」。

### 3.2 合成参数

方案 / 引擎 / 语言 / 回退开关 / 可调参数 / 运行时设置。

**关键设计：面板只渲染引擎真正支持的参数。** 依据是
`GET /voice/capabilities` → `engines[].native_params[key].supported`。
Audio8 的 `pitch` 和 `volume` 都是 `supported: false`，所以面板**不显示**这两个滑块，
只显示后端给的原因文字：

- pitch：Audio8 没有原生音调参数，也没做变速变调后处理
- volume：音量由播放端控制

这不是没做完 —— 一个动了没反应的滑块比没有滑块更糟。要让某个参数出现，
先确认推理服务真的支持它，再写进：

```dotenv
ROLEPLAY_VOICE_AUDIO8_SUPPORTED_PARAMS=["speed","temperature","seed"]
```

参数值域在 `src/roleplay/core/voice/profiles.py:normalize_params()` 里统一 clamp，
面板/脚本/API 三个入口共用一套校验（否则一处漏校验就会把温度当 top_k 传下去）。

### 3.3 音色克隆

上传参考音频 → 授权确认 → 探测时长 → 保存 → 建档案 → 绑角色。

- **授权是服务端硬门槛**：`save_reference(consent_confirmed=True)` 是必填，
  不是 UI 里一个可以绕过的勾选框。克隆他人声音需要本人同意。
- 时长探测不要求你装 ffmpeg：WAV 直读 RIFF 头；其他格式尝试 `ffprobe`（有就用）。
  两者都拿不到时 `duration_sec = 0.0` 表示**「未知」而非「零长度」**，会放行并提示
  「长度限制未校验」——不会因为探测失败就拒掉一个合法文件。
- 参考音频存在 `data/voice/references/`（**用户声纹，不入库**）。
- 素材建议：3–60 秒、单人、无 BGM、无混响。

### 3.4 游戏原声

`frontend/assets/voice/<char>/manifest.json` 里已有的游戏原声片段。

- 现状：`wu_ming_zhe` 共 133 段（中配 48 / 英配 85），9 个槽位
  （`enter/click/happy/sad/surprise/sleep/idle/intel/battle`），每段带双语字幕。
- **面板列出全部现有配音**，不受合成语言收窄影响：`ROLEPLAY_VOICE_LANGUAGES_ALLOWED`
  只约束 TTS 合成，原声是已录好的真人素材 —— 桌面宠物与 QQ 的中/EN 切换、
  `!lang` 指令照常可用。接口上分成 `capabilities.languages`（合成）与
  `capabilities.clip_languages`（原声）两个字段，别再合并。
  接口上体现为 `capabilities.languages`（合成）与 `capabilities.clip_languages`（原声）两个字段。
- 播放走静态路径 `/assets/voice/...`，不经后端；字幕文字单独列出 ——
  **音频和字幕是两件独立的事**，面板不会因为播了某段就把当前回复文本当字幕。

### 3.5 运行诊断

推理服务在线状态、显存相关提示、托管进程、缓存、运行时设置来源。

- 托管进程：`ROLEPLAY_VOICE_AUDIO8_COMMAND` 配好后，面板可以一键启停。
  **只允许回环地址**（`127.0.0.1`/`localhost`/`::1`）——主程序会把本机
  文件路径放进请求体，而推理服务通常无鉴权，暴露到局域网等于把「读本机文件 +
  用别人声纹合成」开放给同网段。`0.0.0.0` 与 `127.0.0.1.evil.com` 这类写法
  也会被拒：前者表示监听所有网卡，后者是外部域名。
- 「全部恢复为 .env 默认」= 清空 `runtime.json` 的覆盖项。
- 缓存上限字段是 `limit_bytes`（不是 `max_bytes`）。

---

## 4. 五种方案

| ID | 面板标签 | 引擎 | 原声优先 | 克隆 | 适用 |
|---|---|---|---|---|---|
| `audio8_clone` | A · 英文 Audio8 克隆（推荐） | audio8 | ✗ | ✓ | 主线 |
| `clip_first` | B · 原声优先 + Audio8 补充 | audio8 | ✓ | ✓ | 有原声素材的角色 |
| `audio8_preset` | C · 纯 Audio8 通用预设 | audio8 | ✗ | ✗ | 没有参考音频，先听效果 |
| `edge_light` | D · Edge 轻量（免 GPU） | edge | ✗ | ✗ | 显存被 LLM 占满 / 出差无卡 |
| `clip_only` | E · 仅游戏原声 / 静音 | —（不合成） | ✓ | ✗ | 不想让模型说话 |

参数优先级（高 → 低）：

```
本次请求 > 角色绑定覆盖 > 角色档案 > 方案预设 > 全局 .env > 后端安全默认
```

`resolve_params()` 返回的 `sources` 逐项记录每个值来自哪一层 —— 面板和日志靠它回答
「为什么声音是这样」。

两个方案有额外语义，光看表会误会：

- **A/B/C 缺参考音频时**不会报错，会在 `sources["reference"]` 记「参考音频缺失（已降级）」
  并退回模型自带音色 —— 否则没素材的用户连声音都没有。
- **E · 仅游戏原声 / 静音**根本不允许合成：`synthesize()` 会直接抛
  `VoiceEngineError("当前方案为「仅游戏原声 / 静音」，不合成新语音")`。
  表里 engine 列填 `—` 就是这个意思 —— 它不需要引擎。但面板的**试听/诊断**显式点名引擎时
  仍然放行，否则没法在选静音的状态下调音色。
- **「优先播游戏原声」`use_clip_first` 目前只存不生效**（网页朗读链路不消费它）。
  原声切片自带台词，在显示本轮回复文字的同时播一条无关原声会让字幕和声音对不上，
  这正是设计里禁止的。要支持得让前端改显示切片自带双语字幕，属后续阶段。
  游戏原声仍由桌面宠物与 QQ 通道各自播放。

### 4.1 合成语言收窄（`ROLEPLAY_VOICE_LANGUAGES_ALLOWED`）

默认 `en`：**合成**（TTS）只提供英文。它只管"用哪套音色/参考音频"，不影响
游戏原声，也不影响回复文字的语言。

**为什么是一个收窄开关而不是删代码。** 中文能力（Edge 中文音色、48 段中配切片、
双语言档案）都已实现并测试过，删掉是净损失。用一个集合收窄，恢复只改一行配置。

#### 合成 vs 原声：两个概念，别合并

| 概念 | 决定什么 | 来源 | 收窄后 |
|---|---|---|---|
| 合成语言 | TTS 用哪套音色/参考音频 | `allowed_languages()` | 只 `en` |
| 原声语言 | 能听哪几种已录好的真人配音 | `clip_languages()` / manifest | 仍 `en, zh` |

早期版本把两者共用同一个开关，结果**桌面宠物的中/EN 切换被一起关掉**——
用户要的是"合成只出英文"，不是"不许听中文原声"。这是个 bug，已修。
如果以后要再加语言相关的开关，先问自己它属于上面哪一行。

#### 收窄点（仅合成侧）

| 位置 | 收窄后行为 |
|---|---|
| `VoiceService.effective_language()` | 配置成 zh 而集合只有 en → 回落 en |
| `resolve_params()` 语言段 | 请求/profile 传 zh → 记 `sources["language"]="本次请求 'zh' 未启用，已改用 en"` |
| `capabilities.languages` | 下发 `["en"]`，面板据此渲染**合成**语言下拉 |
| 面板语言下拉 / 素材语言下拉 | 只有一个选项时**禁用**控件并说明改哪里（不做能点但没用的下拉） |
| `VoiceProfileStore.save_profile` | 旧档案带 zh → 归到 en，**不报错**（用户改的是名字，不该整单失败） |
| `save_reference` | 素材语言归到允许集合，避免与档案语言对不上 |

#### 原声侧（不受上面影响）

| 位置 | 行为 |
|---|---|
| `capabilities.clip_languages` | 原声库里实际有配音的语言（按 manifest），如 `["en","zh"]` |
| `/voice/clips` 与 `clip_detail` | 按磁盘实际内容列出；显式请求库里没有的语言 → 400「原声库没有 xx 配音」 |
| `VoiceReplyService.get_lang/set_lang` | 按原声库可用语言夹取，**不读合成白名单** |
| QQ `!lang zh` | 原声库有中配就成功；真没有才回「原声库没有 zh 配音」 |
| `pet-voice.js` | 拉 `capabilities.clip_languages`；`toggleLang()` 按原声库集合循环 |
| `pet-subtitle.js` 语言徽章 | 仅当原声库只有一种配音时才降级成纯标签 |

不影响的部分：**回复文字的语言**（那是人设/模型的事）。

想恢复中文合成：`ROLEPLAY_VOICE_LANGUAGES_ALLOWED=zh,en`（顺序即优先级，第一个是默认）。
原声无需任何配置——放多少种素材就能听多少种。

---

## 5. 接口

保留旧的 `POST /voice/tts`（表单 `text/voice_id/speed/pitch/volume`，新增可选
`character_id`），内部已改为走 VoiceService。新增：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/voice/capabilities` | 引擎能力、方案列表、限制（面板启动时拉一次） |
| GET/PUT | `/voice/runtime` | 运行时设置（写 `runtime.json`，空串=清除该键） |
| GET/POST | `/voice/profiles` | 声音档案列表 / 新建 |
| GET/PUT/DELETE | `/voice/profiles/{id}` | 档案读写删 |
| GET/PUT/DELETE | `/voice/characters/{cid}/binding` | 角色绑定（PUT 会镜像到角色卡） |
| POST | `/voice/synthesize` | 正文合成 |
| POST | `/voice/preview` | 试听（不落盘、不改绑定） |
| POST | `/voice/stop` | 叫停排队中的合成 |
| GET/POST | `/voice/references` | 克隆素材列表 / 上传 |
| GET | `/voice/references/{id}/audio` | 回放素材（`data/` 不在静态挂载里，必须经服务端） |
| DELETE | `/voice/references/{id}` | 删素材 |
| GET | `/voice/clips` | 原声库清单 |
| GET | `/voice/clips/{character}?lang=&slot=` | 某角色的原声片段 |
| GET | `/voice/engines/audio8/status` | 推理服务状态 + 进程 + 缓存 + 运行时 |
| POST | `/voice/engines/audio8/{start,stop,test}` | 托管启停 / 端到端自检 |
| GET/DELETE | `/voice/cache` | 合成缓存统计 / 清空 |
| POST | `/voice/params/normalize` | 参数提交前自检 |

限流只挂在 `/synthesize`、`/preview`、`POST /references`、`/engines/audio8/test`。
面板高频轮询的状态查询**不挂**限流 —— 否则正常开着面板就会把自己 429 掉。

响应头：`X-Voice-Engine`、`X-Voice-Fallback`、`X-Voice-Voice`、`X-Voice-Elapsed-Ms`，
回退时另有 `X-Voice-Fallback-Reason`（UTF-8 hex，因为 HTTP 头不能直接放中文）。

错误语义：引擎不可用 → **503**（可重试）；参数错误 → **400**（不可重试，不回退）。
参数类错误不回退的理由：换引擎只会换个音色继续错。

---

## 6. 缓存

`data/voice/cache/`，按 mtime 做 LRU，上限 `ROLEPLAY_VOICE_CACHE_MAX_BYTES`（默认 512MB）。

缓存键**必须**包含：

- 引擎名
- 模型身份（`voice_audio8_model` + `response_format` + `param_map`）
- 参考音频摘要（meta 的 `sha256`，取不到则退化为路径+大小）
- 全部生效参数（`cache_fingerprint()`）
- 文本

为什么较真：换模型/换参考音频后音色全变，键里少了任何一项，「升级后还是老声音」
都会变成一个极难排查的问题。

---

## 7. 已知限制与实测注意

- **粤语等非训练覆盖的方言退化严重**（第三方实测粤语 CER 31.35%），必须自己实测再上线。
- 中文不是这次的主线（用户明确以英文为主）。中文保留兼容路径，但音质不承诺。
  默认配置 `ROLEPLAY_VOICE_LANGUAGES_ALLOWED=en` 只关闭**中文合成**；
  48 段中配原声与宠物/QQ 的中英切换仍然可用，详见 §4.1。
- 语言选择 ≠ 翻译。`ROLEPLAY_VOICE_LANGUAGE=en` 只决定用哪套音色说话；
  **TTS 不会把中文回复翻译成英文**。要英文回复，得让角色本身用英文说话。
- 语音失败**绝不丢文字回复**：合成失败只是没有声音，聊天照常。
- 原声播报（`voice_reply.py`）与 TTS 是两条独立通道，情绪匹配阈值、冷却、去重逻辑
  都还在原处，本次没有改动它们的行为。
- 语言收窄后，若角色卡仍用英文名/人设，回复文字是英文（人设决定），语音也是英文，
  两者一致；若人设本身在讲中文，会出现"中文文字 + 英文音色念中文"的错配 ——
  这属于人设配置问题，不是语音链路 bug。

---

## 7.5 自己实现图生成器时必踩的三个坑

`scripts/audio8/server.py` 为了性能绕开了官方 `generate()`，改用手写循环 + CUDA Graph。
如果你要改这段代码，这三处是实际踩过的：

**1. EOS 在语义区间之外，必须单独并进候选。**
`semantic_begin_id=151678`、`semantic_end_id=155773`，而 `eos_token_id=151645`
——**小于 begin**。只对 `[begin, end]` 取 argmax 的结果是永远取不到 EOS，
模型会一路生成到 2048 上限（表现为「8 MB 的 wav、81 秒才返回」）。
官方 `_sample_semantic` 是靠 `ArkttsSemanticLogitsProcessor` 把 EOS 单独放进来解决的。

**2. KV cache 要原地清零，不能每句重建。**
CUDA Graph 捕获时把 cache 写入固化成了当时的张量地址。若在 `_reset_caches()` 里调
`_setup_generation_caches()` 换新张量，replay 会写进旧张量、而 `_slow_step` 读的是新张量
——表现为 semantic 永远卡在 `151678`（begin id）不变。正确做法：第一次建好，之后
`c.keys.zero_(); c.values.zero_()`（放 `torch.no_grad()` 里，否则报
`Inplace update to inference tensor outside InferenceMode`）。

**3. 采样参数取 `generation_config`，不是 `config`。**
两者不同：`config` 是 top_p=1.0 / temperature=1.0，`generation_config` 是 0.9 / 0.7。
官方 `generate()` 不传参时用的是后者。用错了在 bf16 下会因为 0.25 量级的近似平局
在某帧选到不同 token，然后整段轨迹分叉（听起来仍正常，但和官方输出不一致）。

另外：生成期必须 `with sdpa_kernel(SDPBackend.MATH)`，与官方一致。

> **关于「与官方逐帧一致」**：第 0 帧可以做到完全一致（已实测），但整段不能。
> 实测 `scripts/audio8/_verify_parity.py` 三句都是 `identical=False`，且首次分歧帧
> 每次跑都可能变（#1 / #2 / #17），分歧位置多在 codebook 第 6~9 位。
> 原因是 fast 分支每帧串行 10 步，bf16 的 1-ulp 差异会在 10 步里放大成不同的 argmax；
> 这与前面第 3 条（top_p 取错导致 0.25 量级的近似平局）是同一类现象的另一种表现。
> **这不影响可用性**：音频时长、RMS、峰值都正常，听起来是同一个声音念同一句话，
> 只是采样到了另一条同样合法的轨迹——和 `do_sample=true` 每次都不同是同一个道理。
> 所以别拿「和官方 generate 逐字节相同」当验收标准，那是做不到的。

---

## 8. 回归检查清单

改完这一块，至少要跑：

```powershell
.venv\Scripts\python.exe -m pytest tests/test_voice.py tests/test_voice_center.py -q
.venv\Scripts\python.exe -m pytest tests/test_qq_voice.py tests/test_qq_onebot.py -q
.venv\Scripts\python.exe -m pytest -q          # 全套应全绿
node --check frontend\js\voice-center.js
node --check frontend\js\voice.js
node --check frontend\js\chat.js
node --check frontend\js\pet-voice.js
node --check frontend\js\pet-subtitle.js
```

语言相关改动（`ROLEPLAY_VOICE_LANGUAGES_ALLOWED`）另外跑：

```powershell
.venv\Scripts\python.exe -m pytest tests/test_voice_center.py -q -k "Language or clips"
```

这组用例专盯"只做了一半"的状态：面板能选但保存报错、合成与原声互相串味。
其中 `test_clip_list_ignores_synth_language_whitelist` 与
`test_qq_voice_lang_follows_clip_library_not_synth_whitelist` 是**回归测试**：
它们锁死"合成语言白名单不许影响原声"，防止有人再次把两个概念合并。

原声语言相关还要跑宠物 e2e（真开浏览器点中/EN 切换）：

```powershell
.venv\Scripts\python.exe tests\e2e_pet_voice.py http://127.0.0.1:8777/pet.html
```

面板本身要真开一遍（后端 `uvicorn roleplay.main:app --port 8777` 起着的时候）：

```powershell
.venv\Scripts\python.exe tests\e2e_voice_center.py http://127.0.0.1:8777/
```

它验证弹层能开、五个标签页各自渲染出内容、诊断页徽章正常、原声库能列出片段、
Esc 能关，并且全程没有 `pageerror` 与新的 `console error`。
注意脚本会忽略 `desktop-pet.js` 探测 `127.0.0.1:3923x/ping` 的 CSP 报错 ——
那是既有设计（探不通即视为桌面端未运行），与声音中心无关。

默认配置下必须**零行为变化**：`ROLEPLAY_VOICE_ENGINE=edge` + `BASE_URL` 为空时，
`Audio8Engine.available()` 恒为假，所有请求照旧走 Edge。这条是整个改造的安全阀。
