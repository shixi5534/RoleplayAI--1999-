import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  AudioLines,
  Check,
  CircleStop,
  Cloud,
  Gauge,
  HardDrive,
  LoaderCircle,
  Mic,
  Play,
  Radio,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Volume2,
  VolumeX,
  Waves,
} from "lucide-react";
import type { Preferences, VoiceCapabilities } from "../types";
import {
  fetchAudio8Status,
  fetchVoiceCapabilities,
  previewVoice,
  updateVoiceRuntime,
} from "../lib/api";
import { DrawerShell } from "./DrawerShell";

interface Props {
  preferences: Preferences;
  onPreferencesChange: (next: Preferences) => void;
  characterId: string | null;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
  onCapabilitiesChange?: (capabilities: VoiceCapabilities) => void;
  onClose: () => void;
}

const EDGE_VOICES = [
  { id: "zh-CN-XiaoxiaoNeural", label: "晓晓 · 温柔清亮（中文）" },
  { id: "zh-CN-XiaoyiNeural", label: "晓伊 · 灵动俏皮（中文）" },
  { id: "zh-CN-YunxiNeural", label: "云希 · 沉稳少年（中文）" },
  { id: "zh-CN-YunjianNeural", label: "云健 · 深沉讲述（中文）" },
  { id: "zh-TW-HsiaoChenNeural", label: "晓臻 · 柔和台湾腔（中文）" },
  { id: "en-US-AriaNeural", label: "Aria · warm & expressive（English）" },
  { id: "en-GB-SoniaNeural", label: "Sonia · soft British（English）" },
];

export function VoiceDrawer({
  preferences,
  onPreferencesChange,
  characterId,
  onNotify,
  onCapabilitiesChange,
  onClose,
}: Props) {
  const [capabilities, setCapabilities] = useState<VoiceCapabilities | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [switchingPlan, setSwitchingPlan] = useState("");
  const [previewing, setPreviewing] = useState("");
  const [audio8Online, setAudio8Online] = useState<boolean | null>(null);
  const [previewText, setPreviewText] = useState("Good evening. The moon is lovely tonight, isn't it?");
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string>("");
  // Every preview attempt gets a run id and an AbortController: stopping,
  // starting another preview, or closing the drawer cancels the in-flight
  // request, so a late response can never start playing after the user asked
  // it to stop (or after the component unmounted).
  const previewRunRef = useRef(0);
  const previewAbortRef = useRef<AbortController | null>(null);

  const stopPreview = () => {
    previewRunRef.current += 1;
    previewAbortRef.current?.abort();
    previewAbortRef.current = null;
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.onended = null;
      audioRef.current.onerror = null;
      audioRef.current = null;
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = "";
    }
    setPreviewing("");
  };

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [next, status] = await Promise.all([
        fetchVoiceCapabilities(),
        fetchAudio8Status().catch(() => null),
      ]);
      setCapabilities(next);
      setAudio8Online(status?.probe?.online ?? null);
      onCapabilitiesChange?.(next);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "读取声音能力失败");
    } finally {
      setLoading(false);
    }
  }, [onCapabilitiesChange]);

  useEffect(() => {
    void refresh();
    return () => stopPreview();
  }, [refresh]);

  const updatePrefs = (patch: Partial<Preferences>) => {
    onPreferencesChange({ ...preferences, ...patch });
  };
  const updateVoicePrefs = (patch: Partial<Preferences["voice"]>) => {
    onPreferencesChange({ ...preferences, voice: { ...preferences.voice, ...patch } });
  };

  const choosePlan = async (planId: string) => {
    if (!capabilities || switchingPlan) return;
    if (planId === capabilities.runtime.plan) return;
    setSwitchingPlan(planId);
    try {
      await updateVoiceRuntime({ plan: planId });
      await refresh();
      const selected = capabilities.plans.find((item) => item.id === planId);
      onNotify(`声音方案已切换为「${selected?.label.replace(/^[A-E] · /, "") ?? planId}」`, "success");
    } catch (reason) {
      onNotify(reason instanceof Error ? reason.message : "声音方案切换失败", "error");
    } finally {
      setSwitchingPlan("");
    }
  };

  const edgeVoiceFor = (text: string): string => {
    const preferred = preferences.voice.edgeVoice;
    if (/[\u3400-\u9fff]/.test(text)) {
      return preferred.startsWith("zh") ? preferred : "zh-CN-XiaoxiaoNeural";
    }
    return preferred.startsWith("en") ? preferred : "en-US-AriaNeural";
  };

  const playBlob = (blob: Blob, label: string) => {
    stopPreview();
    const url = URL.createObjectURL(blob);
    audioUrlRef.current = url;
    const audio = new Audio(url);
    audioRef.current = audio;
    setPreviewing(label);
    audio.onended = () => stopPreview();
    audio.onerror = () => {
      stopPreview();
      onNotify("音频已经生成，但浏览器无法播放它", "error");
    };
    void audio.play().catch(() => {
      stopPreview();
      onNotify("请先点击页面，让浏览器允许播放声音", "info");
    });
  };

  const previewCurrent = async () => {
    if (!capabilities || previewing) {
      stopPreview();
      return;
    }
    const text = previewText.trim();
    if (!text) {
      onNotify("先写一句想听的话", "info");
      return;
    }
    stopPreview();
    const runId = previewRunRef.current;
    const controller = new AbortController();
    previewAbortRef.current = controller;
    const isStale = () => runId !== previewRunRef.current;
    setPreviewing("current");
    const useEdgeDirectly =
      capabilities.runtime.engine === "audio8" && audio8Online === false;
    try {
      let blob: Blob;
      if (useEdgeDirectly) {
        blob = await previewVoice({
          text,
          characterId: characterId ?? "",
          engine: "edge",
          language: capabilities.runtime.language,
          overrides: { voice_id: edgeVoiceFor(text), speed: preferences.voice.speed },
          signal: controller.signal,
        });
        if (isStale()) return;
        onNotify("本机 Audio8 未启动，已用 Edge 在线音色试听", "info");
      } else {
        try {
          blob = await previewVoice({
            text,
            characterId: characterId ?? "",
            engine: capabilities.runtime.engine,
            language: capabilities.runtime.language,
            signal: controller.signal,
          });
        } catch (primaryError) {
          if (isStale()) return;
          if (capabilities.runtime.engine !== "audio8") throw primaryError;
          blob = await previewVoice({
            text,
            characterId: characterId ?? "",
            engine: "edge",
            language: capabilities.runtime.language,
            overrides: { voice_id: edgeVoiceFor(text), speed: preferences.voice.speed },
            signal: controller.signal,
          });
        }
      }
      if (isStale()) return;
      previewAbortRef.current = null;
      playBlob(blob, "current");
    } catch (reason) {
      if (isStale()) return;
      setPreviewing("");
      onNotify(reason instanceof Error ? reason.message : "试听失败", "error");
    }
  };

  const previewEdge = async () => {
    if (previewing) {
      stopPreview();
      return;
    }
    stopPreview();
    const runId = previewRunRef.current;
    const controller = new AbortController();
    previewAbortRef.current = controller;
    const isStale = () => runId !== previewRunRef.current;
    setPreviewing("edge");
    try {
      const text = previewText.trim() || "Good evening. The moon is lovely tonight, isn't it?";
      const blob = await previewVoice({
        text,
        characterId: characterId ?? "",
        engine: "edge",
        language: capabilities?.runtime.language ?? "en",
        overrides: { voice_id: edgeVoiceFor(text), speed: preferences.voice.speed },
        signal: controller.signal,
      });
      if (isStale()) return;
      previewAbortRef.current = null;
      playBlob(blob, "edge");
    } catch (reason) {
      if (isStale()) return;
      setPreviewing("");
      onNotify(reason instanceof Error ? reason.message : "Edge 试听失败", "error");
    }
  };

  const engineLabel = (engine: string) =>
    capabilities?.engines.find((item) => item.engine === engine)?.label ?? engine;
  const activeEngine = capabilities?.engines.find((item) => item.engine === capabilities.runtime.engine);
  const audio8Offline =
    capabilities?.runtime.engine === "audio8" && audio8Online === false;
  const activeEngineReady = !!activeEngine?.available && !audio8Offline;

  return (
    <DrawerShell
      eyebrow="VOICE ATELIER · 声音工坊"
      title="让沉默有声音"
      subtitle="调整她说话的方式：一段朗读，也可以是你轻声说出的那一句。"
      icon={<AudioLines size={22} />}
      size="lg"
      onClose={onClose}
      headerExtra={
        <button type="button" className="btn-ghost btn-sm voice-refresh" onClick={() => void refresh()} disabled={loading}>
          <RefreshCw size={14} className={loading ? "spin" : ""} /> 刷新状态
        </button>
      }
    >
      {loading && !capabilities ? (
        <div className="drawer-loading">
          <span className="l2d-orbit" />
          <p>正在听一听声音服务的呼吸…</p>
        </div>
      ) : error && !capabilities ? (
        <div className="drawer-empty">
          <VolumeX size={30} />
          <h3>声音服务暂时没有回应</h3>
          <p>{error}</p>
          <button type="button" className="btn-primary btn-sm" onClick={() => void refresh()}>
            <RefreshCw size={14} /> 重新检查
          </button>
        </div>
      ) : capabilities ? (
        <div className="voice-layout">
          <section className="voice-overview-card">
            <div className="voice-overview-head">
              <div className="voice-orb">
                <Waves size={25} />
                <i className={preferences.voice.autoSpeak ? "is-on" : ""} />
              </div>
              <div>
                <span className="eyebrow">NOW USING</span>
                <h3>{capabilities.plan?.label.replace(/^[A-E] · /, "") ?? "跟随服务端方案"}</h3>
                <p>
                  <span className={`channel-led ${activeEngineReady ? "is-on" : ""}`} />
                  {engineLabel(capabilities.runtime.engine)}
                  {audio8Offline
                    ? " · 本机服务未启动"
                    : activeEngine?.available === false
                      ? " · 未就绪"
                      : " · 可用"}
                </p>
              </div>
              <span className={`voice-online-badge ${audio8Offline ? "is-warn" : ""}`}>
                {audio8Offline
                  ? "当前方案引擎未启动"
                  : capabilities.tts_backend_enabled
                    ? "服务端语音已开启"
                    : "服务端语音已关闭"}
              </span>
            </div>
            <div className="voice-stats-row">
              <div>
                <small>主用语言</small>
                <b>{capabilities.language === "zh" ? "中文" : capabilities.language === "en" ? "English" : capabilities.language || "—"}</b>
              </div>
              <div>
                <small>排队等待</small>
                <b>
                  {capabilities.queue?.depth ?? 0} / {capabilities.queue?.max_depth ?? 8}
                </b>
              </div>
              <div>
                <small>失败回退 Edge</small>
                <b>{capabilities.fallback_edge ? "已开启" : "未开启"}</b>
              </div>
            </div>
            {audio8Offline && (
              <div className="voice-offline-warning" role="status">
                <AlertTriangle size={15} />
                <div>
                  <b>Audio8 推理服务目前没有运行</b>
                  <p>
                    对话朗读会自动改用 Edge 在线音色，不影响继续聊天。你也可以切换方案并随时试听。
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-soft btn-sm"
                  onClick={() => void choosePlan("edge_light")}
                  disabled={!!switchingPlan}
                >
                  切换到 Edge 轻量
                </button>
              </div>
            )}
            <p className="voice-overview-note">
              服务端声音不可用、或朗读失败时，Lunaria 会先尝试 Edge 在线音色，再尝试浏览器自带朗读；
              不会让文字回复因此消失。
            </p>
          </section>

          <section className="voice-section">
            <div className="subsection-heading">
              <div>
                <h3>朗读偏好</h3>
                <p>让每一句回复在读屏时也拥有温度。</p>
              </div>
            </div>
            <div className="preference-list">
              <div className="preference-row">
                <span className="preference-icon">
                  <Volume2 size={17} />
                </span>
                <div className="preference-copy">
                  <b>自动朗读回复</b>
                  <small>回复完整生成后，自动把文字读给你听；生成途中不会打断思路。</small>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={preferences.voice.autoSpeak}
                  className={`toggle-switch ${preferences.voice.autoSpeak ? "is-on" : ""}`}
                  onClick={() => updateVoicePrefs({ autoSpeak: !preferences.voice.autoSpeak })}
                  aria-label="自动朗读回复"
                >
                  <i />
                </button>
              </div>
              <div className="preference-row">
                <span className="preference-icon">
                  {preferences.muted ? <VolumeX size={17} /> : <AudioLines size={17} />}
                </span>
                <div className="preference-copy">
                  <b>让整个舞台安静下来</b>
                  <small>开启后不会自动朗读、也不会响应手动朗读；角色 Still 会用文字陪着你。</small>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={preferences.muted}
                  className={`toggle-switch ${preferences.muted ? "is-on" : ""}`}
                  onClick={() => updatePrefs({ muted: !preferences.muted })}
                  aria-label="静音整个舞台"
                >
                  <i />
                </button>
              </div>
              <div className="preference-row preference-slider-row">
                <span className="preference-icon">
                  <Gauge size={17} />
                </span>
                <div className="preference-copy">
                  <b>
                    语速 <em>{preferences.voice.speed.toFixed(2)}×</em>
                  </b>
                  <small>慢一点适合低语，快一点适合轻快的闲谈。</small>
                  <input
                    type="range"
                    min="0.6"
                    max="1.5"
                    step="0.05"
                    value={preferences.voice.speed}
                    onChange={(event) => updateVoicePrefs({ speed: Number(event.target.value) })}
                    aria-label="朗读语速"
                    style={
                      {
                        "--progress": `${((preferences.voice.speed - 0.6) / 0.9) * 100}%`,
                      } as React.CSSProperties
                    }
                  />
                </div>
              </div>
              <div className="preference-row preference-select-row">
                <span className="preference-icon">
                  <Radio size={17} />
                </span>
                <div className="preference-copy">
                  <b>首选在线音色</b>
                  <small>仅当服务端使用 Edge 轻量方案，或回退到 Edge 时生效。</small>
                </div>
                <select
                  value={preferences.voice.edgeVoice}
                  onChange={(event) => updateVoicePrefs({ edgeVoice: event.target.value })}
                  aria-label="首选在线音色"
                >
                  {EDGE_VOICES.map((voice) => (
                    <option key={voice.id} value={voice.id}>
                      {voice.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </section>

          <section className="voice-section">
            <div className="subsection-heading">
              <div>
                <h3>声音方案</h3>
                <p>服务端方案决定实际合成引擎。切换立即生效，并会持久保存。</p>
              </div>
            </div>
            <div className="plan-grid" role="radiogroup" aria-label="声音方案">
              {capabilities.plans.map((plan) => {
                const selected = capabilities.runtime.plan === plan.id;
                const busy = switchingPlan === plan.id;
                const isLocal = plan.engine === "audio8";
                const engineAvailable = capabilities.engines.find((item) => item.engine === plan.engine)?.available ?? true;
                const localOffline = isLocal && audio8Online === false;
                return (
                  <button
                    key={plan.id}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    className={`plan-card ${selected ? "is-selected" : ""}`}
                    onClick={() => void choosePlan(plan.id)}
                    disabled={!!switchingPlan}
                  >
                    <span className="plan-icon">{isLocal ? <HardDrive size={17} /> : <Cloud size={17} />}</span>
                    <span className="plan-copy">
                      <b>{plan.label.replace(/^[A-E] · /, "")}</b>
                      <small>{plan.description}</small>
                      <em>
                        <i className={engineAvailable && !localOffline ? "is-ok" : "is-warn"} />
                        {isLocal
                          ? localOffline
                            ? "本机 Audio8 服务未启动"
                            : "本机 Audio8 服务已配置"
                          : "在线 Edge 音色，无需显卡"}{" "}
                        · {plan.engine === "audio8" ? "Audio8" : "Edge"}
                      </em>
                    </span>
                    <span className="plan-check" aria-hidden="true">
                      {busy ? <LoaderCircle size={14} className="spin" /> : selected ? <Check size={14} /> : null}
                    </span>
                  </button>
                );
              })}
            </div>
            <div className="voice-plan-tip">
              <Sparkles size={14} />
              <p>
                当前服务端使用 <b>{engineLabel(capabilities.runtime.engine)}</b>。如果本机没有启动 Audio8
                推理服务，建议切到「Edge 轻量」得到即时语音；也可以保持现状，失败时会自动改用 Edge 在线音色。
              </p>
            </div>
          </section>

          <section className="voice-section preview-section">
            <div className="subsection-heading">
              <div>
                <h3>试听一句话</h3>
                <p>这只是试听，不会写入对话，也不会改变角色绑定。</p>
              </div>
            </div>
            <div className="voice-preview-box">
              <div className="preview-input-row">
                <input
                  value={previewText}
                  onChange={(event) => setPreviewText(event.target.value)}
                  maxLength={400}
                  placeholder="写一句想听她读的话…"
                  aria-label="试听文字"
                />
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => void previewCurrent()}
                  disabled={switchingPlan !== ""}
                >
                  {previewing === "current" ? <CircleStop size={16} /> : <Play size={16} fill="currentColor" />}
                  {previewing === "current" ? "停止试听" : "试听当前方案"}
                </button>
                <button
                  type="button"
                  className="btn-soft"
                  onClick={() => void previewEdge()}
                  disabled={switchingPlan !== ""}
                  title="跳过当前方案，直接用 Edge 朗读这句（英文）"
                >
                  {previewing === "edge" ? <CircleStop size={16} /> : <Cloud size={16} />}
                  {previewing === "edge" ? "停止" : "Edge 试听"}
                </button>
              </div>
              <div className="voice-input-note">
                <Mic size={14} />
                <span>
                  对话输入框的「语音」会录制你的声音，交给服务端语音识别；识别出的文字会先放进输入框，确认后再送出。
                </span>
              </div>
            </div>
          </section>
        </div>
      ) : null}
    </DrawerShell>
  );
}
