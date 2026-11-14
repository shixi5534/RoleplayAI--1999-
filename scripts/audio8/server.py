"""Audio8-TTS-Realistic-0.6b 本地推理服务（OpenAI 兼容 /v1/audio/speech）。

为什么要独立进程：主项目 .venv 是 Python 3.13 + torch CPU 版，跑不了这个模型。

性能：官方实现每帧要 1 次 slow + 10 次 fast 前向，在 Windows 上受 WDDM
kernel launch 开销限制，eager 只有 RTF 3~7（5 秒音频要 20~35 秒）。
本服务把「一帧」整体捕获成 CUDA Graph，每帧降到约 25ms，RTF≈0.6，
即 5 秒音频约 3 秒出结果。prefill 每句单独跑（0.15s 量级），不能进图，
因为 prompt 宽度随文本长度变化。

启动：
    C:\\audio8\\.venv\\Scripts\\python.exe scripts\\audio8\\server.py
默认监听 127.0.0.1:9880。只绑回环：主程序会把本机文件路径放进请求体，
而这个服务没有鉴权，暴露到局域网等于开放「读本机文件 + 用别人声纹合成」。

v2（2026-11-05）：新增采样解码，**默认关闭**，关闭时与原贪心实现逐字节一致。
原版已完整备份为 server_v1_greedy.py.bak。
开启方式二选一（请求体显式值优先于环境变量）：
  请求体：{"sampling": true, "temperature": 0.3, "top_p": 0.9,
           "top_k": 10, "seed": 42, "min_frames": 0}
  环境变量：AUDIO8_SAMPLING=1 / AUDIO8_TEMPERATURE / AUDIO8_TOP_P /
            AUDIO8_TOP_K / AUDIO8_SEED / AUDIO8_MIN_FRAMES
采样走第二张 CUDA Graph（Gumbel-max + top_k/top_p），fast 分支仍是 argmax；
seed 固定时同一文本可复现。响应头 X-Audio8-Decoding / X-Audio8-Seconds 供 A/B 对照。
"""

import argparse
import io
import os
import threading
import time

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from torch.nn.attention import SDPBackend, sdpa_kernel
from transformers import AutoModel, AutoProcessor


class SpeechRequest(BaseModel):
    model: str = "Audio8-TTS-Realistic-0.6b"
    input: str
    voice: str = ""
    response_format: str = "wav"
    speed: float = 1.0
    # 零样本克隆：参考音频的**本机路径**与它的逐字转写
    ref_audio: str = ""
    ref_text: str = ""
    max_new_tokens: int = 0
    # ---- v2 采样解码：默认关闭，关闭时行为与 v1 贪心实现逐字节一致 ----
    # None = 未指定，落到环境变量；显式传值优先于环境变量。
    sampling: bool | None = None
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    seed: int | None = None
    min_frames: int = 0  # 生成不足这么多帧时禁止 EOS，防「刚开口就收尾」


class Synth:
    """模型 + 图 + 静态 buffer 的持有者。全局单例，串行使用。"""

    def __init__(self, model_dir: str, device: str = "cuda"):
        self.device = device
        self.processor = AutoProcessor.from_pretrained(model_dir, trust_remote_code=True)
        self.model = (
            AutoModel.from_pretrained(model_dir, trust_remote_code=True, dtype=torch.bfloat16)
            .eval()
            .to(device)
        )
        cfg = self.model.config
        self.cfg = cfg
        self.NC = int(cfg.num_codebooks)
        self.MAXLEN = int(cfg.max_seq_len)
        self.lo = int(cfg.semantic_begin_id)
        self.hi = int(cfg.semantic_end_id)
        # EOS 在语义区间之外（151645 < 151678），必须单独并进候选，
        # 否则 argmax 永远取不到 EOS，模型会一路生成到 max_seq_len。
        self.eos = int(cfg.eos_token_id)
        self.sr = int(cfg.codec_sample_rate)
        # 采样参数取 generation_config：官方 generate() 不传参时用的就是它。
        # 用 model.config 会拿到 top_p=1.0/temperature=1.0，虽然 argmax 不变，
        # 但保持与官方一致更省心。
        gen = self.model.generation_config
        self.top_k = int(getattr(gen, "top_k", 50) or 50)
        self.top_p = float(getattr(gen, "top_p", 0.9) or 0.9)
        self.temperature = float(getattr(gen, "temperature", 0.7) or 0.7)
        self.lock = threading.Lock()

        # ---- 静态 buffer（图体只能读写固定地址）----
        dev = device
        self.K = self.hi - self.lo + 2  # 4096 个语义 token + EOS，共 4097 个候选
        # 采样参数与噪声也是静态 buffer：CUDA Graph 固化的是地址，内容每帧在图外刷新。
        # 初始取值让采样图退化成 argmax，捕获时不会读到脏数据。
        self.sem_noise = torch.zeros(1, self.K, dtype=torch.float32, device=dev)
        self.temp_buf = torch.ones(1, dtype=torch.float32, device=dev)
        self.top_p_buf = torch.full((1,), 2.0, dtype=torch.float32, device=dev)
        self.top_k_buf = torch.full((1,), float(self.K), dtype=torch.float32, device=dev)
        self.eos_mask = torch.zeros(1, 1, dtype=torch.float32, device=dev)
        self._rows_k = torch.arange(self.K, device=dev, dtype=torch.long)
        self._eos_id = torch.full((1,), self.eos, dtype=torch.long, device=dev)
        self._rng = torch.Generator(device=dev)
        self.graph_sampled = None
        self.pos_phys = torch.zeros(1, dtype=torch.long, device=dev)
        self.pos_tok = torch.zeros(1, 1, dtype=torch.long, device=dev)
        self.attn = torch.ones(1, self.MAXLEN, dtype=torch.long, device=dev)
        self._rows = torch.arange(self.MAXLEN, device=dev, dtype=torch.long)
        self.slow_in = torch.zeros(1, self.NC + 1, 1, dtype=torch.long, device=dev)
        self.fast_cp = [torch.tensor([p], dtype=torch.long, device=dev) for p in range(self.NC)]
        self.fast_rope = [self.model.fast_freqs_cis[self.fast_cp[p]].clone() for p in range(self.NC)]
        self.fast_mask = [
            self.model._causal_mask(
                torch.ones((1, self.NC), device=dev, dtype=torch.bool), self.fast_cp[p], self.NC
            ).clone()
            for p in range(self.NC)
        ]
        self._build_graph()

    # ---- cache 必须原地清零，不能重建 ----
    # CUDA Graph 捕获时把 cache 写入固化成当时的张量地址。若每次 reset 都调
    # _setup_generation_caches 换新张量，replay 就会写进旧张量，而 _slow_step
    # 读的是新张量 —— 表现为 semantic 永远卡在 semantic_begin_id、永不 EOS。
    # 所以只在第一次建，之后一律 zero_()（放 no_grad 里，避免
    # "Inplace update to inference tensor outside InferenceMode"）。
    def _cache_list(self):
        out = []
        for lyr in list(self.model.layers) + list(self.model.fast_layers):
            c = lyr.attention.kv_cache
            if c is None:
                return None
            out.append(c)
        return out

    def _reset_caches(self):
        caches = self._cache_list()
        # cache 不存在、或已变成 inference tensor（例如刚跑过官方 generate——
        # 它整个被 @torch.inference_mode() 包着），就只能重建一份普通张量。
        # 重建会换地址，所以之后必须再 _build_graph() 一次。
        if caches is None or any(c.keys.is_inference() for c in caches):
            with torch.no_grad():
                self.model._setup_generation_caches(1, self.MAXLEN, torch.bfloat16)
            return
        with torch.no_grad():
            for c in caches:
                c.keys.zero_()
                c.values.zero_()

    def _set_pos(self, p: int):
        self.pos_phys.fill_(p)
        self.pos_tok.fill_(p)
        self.attn[0].copy_((self._rows <= p).long())

    def _pick_semantic(self, logits):
        """在 4096 个语义 token + EOS 之间取 argmax。

        只算 4096 个有效语义 token（官方优化点，避免投影到全部 155776 词表），
        但 EOS 必须一起参与比较——它在语义区间之外，漏掉就会一直生成下去。
        """
        seg = logits[:, self.lo : self.hi + 1]
        idx = seg.argmax(dim=-1) + self.lo
        return torch.where(logits[:, self.eos] > seg.max(dim=-1).values,
                           torch.full_like(idx, self.eos), idx)

    def _graph_body(self):
        """一帧：slow 消费 slow_in → semantic → NC-1 次 fast(argmax)。

        生成期强制 MATH 后端，与官方 generate 一致：bf16 下不同 attention 后端的
        微小数值差会改变 argmax，一旦偏一帧就整段跑偏。
        """
        with sdpa_kernel(SDPBackend.MATH):
            logits, slow_hidden = self.model._slow_step(
                self.slow_in, self.pos_phys, self.pos_tok, self.attn
            )
        # 只对 4096 个有效语义 token（+EOS）求 argmax，而不是全部 155776 词表
        semantic = self._pick_semantic(logits)
        hidden = self.model.fast_project_in(slow_hidden)
        h = hidden
        for lyr in self.model.fast_layers:
            h = lyr(h, self.fast_rope[0], self.fast_mask[0], self.fast_cp[0])
        current = (semantic - self.lo).clamp(0, self.cfg.codebook_size - 1)
        codes = [current]
        hidden = self.model.fast_embeddings(current)[:, None]
        for p in range(1, self.NC):
            h = hidden
            for lyr in self.model.fast_layers:
                h = lyr(h, self.fast_rope[p], self.fast_mask[p], self.fast_cp[p])
            scores = self.model.fast_output(self.model.fast_norm(h))[:, -1]
            current = scores.argmax(dim=-1)
            codes.append(current)
            hidden = self.model.fast_embeddings(current)[:, None]
        return semantic, torch.stack(codes, dim=1)

    def _fast_only(self, slow_hidden, semantic):
        """图外版本，只算 fast 分支（第 0 帧要用 prefill 的结果）。"""
        hidden = self.model.fast_project_in(slow_hidden)
        h = hidden
        for lyr in self.model.fast_layers:
            h = lyr(h, self.fast_rope[0], self.fast_mask[0], self.fast_cp[0])
        current = (semantic - self.lo).clamp(0, self.cfg.codebook_size - 1)
        codes = [current]
        hidden = self.model.fast_embeddings(current)[:, None]
        for p in range(1, self.NC):
            h = hidden
            for lyr in self.model.fast_layers:
                h = lyr(h, self.fast_rope[p], self.fast_mask[p], self.fast_cp[p])
            scores = self.model.fast_output(self.model.fast_norm(h))[:, -1]
            current = scores.argmax(dim=-1)
            codes.append(current)
            hidden = self.model.fast_embeddings(current)[:, None]
        return torch.stack(codes, dim=1)

    # ---- v2：采样解码 ----------------------------------------------------
    # 贪心用的 _graph_body / _pick_semantic 一个字都不改，改成「两张图并存」：
    # sampling=False 走原图，sampling=True 走采样图，切换零回退成本。
    def _candidate_scores(self, logits):
        """把语义区间 logits 与 EOS logit 拼成固定宽度候选池。

        eos_mask>0 时把 EOS 置为 -inf：min_frames 保护期内不许提前收尾。
        官方也是把 EOS 并进候选池（ArkttsSemanticLogitsProcessor），
        区别在于这里用 mask 而非硬比较。
        """
        seg = logits[:, self.lo : self.hi + 1]
        eos_col = logits[:, self.eos : self.eos + 1]
        eos_col = torch.where(
            self.eos_mask > 0, torch.full_like(eos_col, float("-inf")), eos_col
        )
        return torch.cat((seg, eos_col), dim=-1)

    def _sample_from_candidates(self, cand):
        """Gumbel-max：argmax(logits/temp + gumbel) 等价于从 softmax 抽样。

        top_k / top_p 的过滤顺序照官方 ArkttsLegacyTopKTopPLogitsProcessor。
        temp=1 / top_p=2 / top_k=K / noise=0 时退化为 argmax，便于离线自检。
        """
        # 顺序照官方：先在原始 logits 上做 top_k/top_p 过滤，再除温度，再采样。
        # 若先除温度再算 cumsum，低温会把分布压尖、截断点前移，和官方不一致。
        raw = cand.float()
        sorted_scores, sorted_idx = torch.sort(raw, descending=True, dim=-1)
        cumulative = torch.cumsum(torch.softmax(sorted_scores, dim=-1), dim=-1)
        remove_sorted = (cumulative > self.top_p_buf[:, None]) | (
            self._rows_k[None, :].float() >= self.top_k_buf[:, None]
        )
        remove_sorted[..., 0] = False  # 至少留一个候选
        remove = torch.zeros_like(remove_sorted).scatter(1, sorted_idx, remove_sorted)
        scores = raw.masked_fill(remove, float("-inf")) / self.temp_buf
        idx = (scores + self.sem_noise).argmax(dim=-1)
        return torch.where(idx == self.K - 1, self._eos_id, idx + self.lo)

    def _refresh_noise(self):
        """每帧在图外刷新噪声。seed 固定时整段可复现（_verify_repeat 仍成立）。"""
        u = torch.rand((1, self.K), device=self.device, generator=self._rng).clamp_(
            1e-6, 1.0 - 1e-6
        )
        self.sem_noise.copy_(-torch.log(-torch.log(u)))

    def _graph_body_sampled(self):
        """一帧：slow → 采样 semantic → NC-1 次 fast(argmax)。

        fast 分支保持 v1 的 argmax：文档 §7.5 已说明 bf16 下 fast 逐位一致性
        本就做不到，而每帧多 10 次排序会把 RTF 从 0.57 拖回 3+。
        """
        with sdpa_kernel(SDPBackend.MATH):
            logits, slow_hidden = self.model._slow_step(
                self.slow_in, self.pos_phys, self.pos_tok, self.attn
            )
        semantic = self._sample_from_candidates(self._candidate_scores(logits))
        hidden = self.model.fast_project_in(slow_hidden)
        h = hidden
        for lyr in self.model.fast_layers:
            h = lyr(h, self.fast_rope[0], self.fast_mask[0], self.fast_cp[0])
        current = (semantic - self.lo).clamp(0, self.cfg.codebook_size - 1)
        codes = [current]
        hidden = self.model.fast_embeddings(current)[:, None]
        for p in range(1, self.NC):
            h = hidden
            for lyr in self.model.fast_layers:
                h = lyr(h, self.fast_rope[p], self.fast_mask[p], self.fast_cp[p])
            scores = self.model.fast_output(self.model.fast_norm(h))[:, -1]
            current = scores.argmax(dim=-1)
            codes.append(current)
            hidden = self.model.fast_embeddings(current)[:, None]
        return semantic, torch.stack(codes, dim=1)

    def _cache_ids(self):
        caches = self._cache_list()
        if caches is None:
            return None
        return tuple(id(c.keys) for c in caches)

    def _ensure_graph(self):
        """图把 cache 地址固化在 kernel 参数里；cache 一旦被重建（换地址），
        旧图就会往野地址写，必须重新捕获。"""
        if getattr(self, "_graph_cache_ids", None) != self._cache_ids():
            self._build_graph()

    def _build_graph(self):
        """捕获一帧。捕获会写脏 cache，捕获完必须重置，正式跑时重新 prefill。"""
        self._reset_caches()
        with torch.no_grad():
            # 用一个 dummy 帧把 buffer 填成合法状态再捕获
            self.slow_in.zero_()
            self._set_pos(1)
            side = torch.cuda.Stream()
            side.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(side):
                for _ in range(3):
                    self._graph_body()
            torch.cuda.current_stream().wait_stream(side)
            torch.cuda.synchronize()
            self.graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(self.graph, capture_error_mode="relaxed"):
                self.out_sem, self.out_codes = self._graph_body()
            torch.cuda.synchronize()
        self._reset_caches()
        self._graph_cache_ids = self._cache_ids()

    def _ensure_sampled_graph(self):
        """采样图懒捕获：默认路径（贪心）连这张图的存在都不感知。

        这样即使某台机器上 sort/cumsum 无法被 CUDA Graph 捕获，服务照常启动，
        贪心路径与 v1 完全一致；只有真正开采样时才可能失败，且失败可回退。
        """
        if (
            self.graph_sampled is not None
            and getattr(self, "_sampled_cache_ids", None) == self._cache_ids()
        ):
            return
        try:
            self._build_sampled_graph()
        except Exception as exc:  # noqa: BLE001 - 捕获失败必须给出可操作的回退提示
            self.graph_sampled = None
            raise RuntimeError(
                "采样图捕获失败（本机 CUDA Graph 可能不支持 sort/cumsum）：%s；"
                "把 AUDIO8_SAMPLING 关掉即可回到 v1 贪心路径" % exc
            ) from exc

    def _build_sampled_graph(self):
        self._reset_caches()
        self.sem_noise.zero_()
        self.eos_mask.zero_()
        with torch.no_grad():
            self.slow_in.zero_()
            self._set_pos(1)
            side = torch.cuda.Stream()
            side.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(side):
                for _ in range(3):
                    self._graph_body_sampled()
            torch.cuda.current_stream().wait_stream(side)
            torch.cuda.synchronize()
            self.graph_sampled = torch.cuda.CUDAGraph()
            with torch.cuda.graph(self.graph_sampled, capture_error_mode="relaxed"):
                self.out_sem_s, self.out_codes_s = self._graph_body_sampled()
            torch.cuda.synchronize()
        self._reset_caches()
        self._sampled_cache_ids = self._cache_ids()

    def _prefill(self, inputs):
        prompt, prompt_mask = self.model._prepare_prompt(**inputs)
        prompt = prompt.to(self.device)
        prompt_mask = prompt_mask.to(self.device)
        W = prompt.shape[2]
        if W >= self.MAXLEN:
            raise ValueError("文本太长（prompt 宽度 %d ≥ %d）" % (W, self.MAXLEN))
        with torch.no_grad():
            cp = torch.arange(W, device=self.device, dtype=torch.long)
            pos_ids = prompt_mask.cumsum(-1).sub(1).clamp_min(0)
            logits, slow_hidden = self.model._slow_step(prompt, cp, pos_ids, prompt_mask)
        return W, logits, slow_hidden

    def synthesize(
        self,
        text: str,
        *,
        ref_audio: str = "",
        ref_text: str = "",
        max_frames: int = 0,
        speed: float = 1.0,
        sampling: bool = False,
        temperature: float = 0.7,
        top_p: float = 0.9,
        top_k: int = 50,
        seed: int = 0,
        min_frames: int = 0,
    ) -> bytes:
        """sampling=False 时走 v1 贪心图；True 时走采样图（参数全部由调用方给）。"""
        if not text.strip():
            raise ValueError("input 为空")
        if ref_audio:
            if not os.path.isfile(ref_audio):
                raise ValueError("参考音频不存在：%s" % ref_audio)
            if not ref_text.strip():
                raise ValueError("给了参考音频就必须同时给 ref_text（逐字转写）")
            inputs = self.processor(
                text=[text], reference_audio=[ref_audio], reference_text=[ref_text], return_tensors="pt"
            )
        else:
            inputs = self.processor(text=[text], return_tensors="pt")
        inputs = {k: (v.to(self.device) if torch.is_tensor(v) else v) for k, v in inputs.items()}

        with self.lock:
            self._reset_caches()
            self._ensure_graph()
            if sampling:
                self._ensure_sampled_graph()
                self.temp_buf.fill_(float(temperature))
                self.top_p_buf.fill_(float(top_p))
                self.top_k_buf.fill_(float(min(int(top_k), self.K)))
                self._rng.manual_seed(int(seed))
                self.eos_mask.zero_()
                graph = self.graph_sampled
            else:
                graph = self.graph
            W, logits, slow_hidden = self._prefill(inputs)
            if sampling:
                self._refresh_noise()
                sem = self._sample_from_candidates(self._candidate_scores(logits))
                if int(sem) == self.cfg.eos_token_id:
                    # 第 0 帧就 EOS 会让整段为空：禁掉 EOS 重采一次。
                    self.eos_mask.fill_(1.0)
                    self._refresh_noise()
                    sem = self._sample_from_candidates(self._candidate_scores(logits))
                    self.eos_mask.zero_()
            else:
                sem = self._pick_semantic(logits)
            cds = self._fast_only(slow_hidden, sem)
            frames = []
            if int(sem) != self.cfg.eos_token_id:
                frames.append((sem.clone(), cds.clone()))
            limit = int(max_frames) if max_frames > 0 else self.MAXLEN - W
            limit = min(limit, self.MAXLEN - W)
            step = 0
            while len(frames) < limit:
                last_sem, last_cds = frames[-1]
                self.slow_in.copy_(
                    torch.cat((last_sem[:, None], last_cds), dim=1).unsqueeze(-1)
                )
                self._set_pos(W + step)
                if sampling:
                    self.eos_mask.fill_(1.0 if len(frames) < min_frames else 0.0)
                    self._refresh_noise()
                graph.replay()
                torch.cuda.synchronize()
                if sampling:
                    s = self.out_sem_s.clone()
                    c = self.out_codes_s.clone()
                else:
                    s = self.out_sem.clone()
                    c = self.out_codes.clone()
                step += 1
                if int(s) == self.cfg.eos_token_id:
                    break
                frames.append((s, c))
            if not frames:
                raise ValueError("模型没有产出任何帧")
            codes = torch.stack([c for _, c in frames], dim=2)
            with torch.inference_mode():
                wavs, lens = self.model.decode_audio(codes)
            arr = wavs[0].float().cpu().numpy()
            if lens is not None and len(lens):
                arr = arr[: int(lens[0])]
            arr = np.asarray(arr, dtype=np.float32)
            if abs(speed - 1.0) > 1e-6 and speed > 0:
                arr = _resample(arr, speed)
            buf = io.BytesIO()
            sf.write(buf, arr, self.sr, format="WAV")
            return buf.getvalue()


def _resample(arr: np.ndarray, speed: float) -> np.ndarray:
    """线性插值改变时长（只用于 speed 参数，音高会随之变化，属于预期）。"""
    n = int(round(arr.shape[0] / speed))
    if n <= 1:
        return arr
    src = np.linspace(0.0, 1.0, arr.shape[0], endpoint=False)
    dst = np.linspace(0.0, 1.0, n, endpoint=False)
    return np.interp(dst, src, arr).astype(np.float32)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _sampling_options(req: "SpeechRequest") -> dict:
    """请求显式值 > 环境变量 > 代码默认。默认 sampling=False，即 v1 行为。"""
    opt = {
        "sampling": req.sampling if req.sampling is not None else _env_bool("AUDIO8_SAMPLING"),
        "temperature": float(
            req.temperature if req.temperature is not None
            else os.environ.get("AUDIO8_TEMPERATURE", 0.7)
        ),
        "top_p": float(
            req.top_p if req.top_p is not None
            else os.environ.get("AUDIO8_TOP_P", 0.9)
        ),
        "top_k": int(
            req.top_k if req.top_k is not None
            else os.environ.get("AUDIO8_TOP_K", 50)
        ),
        "seed": int(
            req.seed if req.seed is not None
            else os.environ.get("AUDIO8_SEED", 0)
        ),
        "min_frames": int(req.min_frames or os.environ.get("AUDIO8_MIN_FRAMES", 0) or 0),
    }
    if opt["temperature"] <= 0:
        raise HTTPException(status_code=400, detail="temperature 必须 > 0")
    if not 0.0 < opt["top_p"] <= 1.0:
        raise HTTPException(status_code=400, detail="top_p 必须在 (0, 1]")
    if opt["top_k"] < 1:
        raise HTTPException(status_code=400, detail="top_k 必须 >= 1")
    if not 0 <= opt["min_frames"] <= 2048:
        raise HTTPException(status_code=400, detail="min_frames 必须在 [0, 2048]")
    return opt


ENGINE = None
app = FastAPI(title="Audio8 TTS")


@app.get("/health")
def health():
    if ENGINE is None:
        return JSONResponse({"status": "loading"}, status_code=503)
    return {
        "status": "ok",
        "model": "Audio8-TTS-Realistic-0.6b",
        "sample_rate": ENGINE.sr,
        "device": ENGINE.device,
        "rtf": "~0.6 (cuda graph)",
        "decoding": ["greedy (v1)", "sampled (v2, default off)"],
    }


@app.post("/v1/audio/speech")
def speech(req: SpeechRequest):
    if ENGINE is None:
        raise HTTPException(status_code=503, detail="模型仍在加载")
    if req.response_format.lower() not in ("wav", ""):
        raise HTTPException(
            status_code=400,
            detail="本服务只输出 wav（客户端需要别的格式请自行转码）",
        )
    opt = _sampling_options(req)
    t0 = time.time()
    try:
        audio = ENGINE.synthesize(
            req.input,
            ref_audio=req.ref_audio,
            ref_text=req.ref_text,
            max_frames=req.max_new_tokens,
            speed=req.speed,
            **opt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail="合成失败：%s" % exc)
    headers = {
        "X-Audio8-Elapsed-Ms": str(int((time.time() - t0) * 1000)),
        "X-Audio8-Decoding": "sampled" if opt["sampling"] else "greedy",
    }
    try:
        # sf.write 输出的是 IEEE float WAV（format=3），标准库 wave 读不了。
        headers["X-Audio8-Seconds"] = "%.3f" % sf.info(io.BytesIO(audio)).duration
    except Exception:  # noqa: BLE001 - 诊断头失败不影响返回音频
        pass
    return Response(content=audio, media_type="audio/wav", headers=headers)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", default="models/audio8")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9880)
    ap.add_argument("--device", default="cuda")
    args = ap.parse_args()

    global ENGINE
    t0 = time.time()
    print("[audio8] 加载模型：%s" % args.model_dir, flush=True)
    ENGINE = Synth(args.model_dir, args.device)
    print("[audio8] 就绪，用时 %.1fs，采样率 %d" % (time.time() - t0, ENGINE.sr), flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
