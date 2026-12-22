import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CharacterCard, KnowledgeChannel, LLMConfig, LLMOverride, Message, Preferences, Session, VoiceCapabilities } from "./types";
import type { StageCapabilities, StageHandle } from "./lib/model-catalog";
import { LIVE2D_MODELS } from "./lib/model-catalog";
import {
  ApiError,
  fetchChannels,
  fetchCharacter,
  fetchCharacters,
  fetchHistory,
  fetchLlmConfig,
  fetchVoiceCapabilities,
  saveChannels,
  streamChat,
  synthesizeEdgeFallback,
  synthesizeVoice,
} from "./lib/api";
import {
  loadCurrentSessionId,
  loadModelSecret,
  loadModelState,
  loadPreferences,
  loadSessions,
  makeSession,
  mergeServerHistory,
  saveCurrentSessionId,
  savePreferences,
  saveSessions,
} from "./lib/storage";
import { deriveTitle, emotionLabel as emotionText, newId, plainText, primaryName } from "./lib/utils";
import { createFrameCoalescer } from "./lib/frame-coalescer";
import { buildDanmaku, type ChatMode, type DrawerTab } from "./lib/window-model";
import { LeftRail } from "./components/LeftRail";
import { RightRail } from "./components/RightRail";
import { StageWindow } from "./components/StageWindow";
import { DanmakuLayer } from "./components/DanmakuLayer";
import { MessageDeck } from "./components/MessageDeck";
import { Composer } from "./components/Composer";
import { InkCursor } from "./components/InkCursor";
import { GlassLight } from "./components/GlassLight";

const MODE_KEY = "f4.mode.v1";
const TAB_KEY = "f4.tab.v1";
const LOOK_KEY = "f4.look.v1";
const HIDE_KEY = "f4.hide.v1";

function loadMode(): ChatMode {
  try {
    const raw = localStorage.getItem(MODE_KEY);
    return raw === "list" || raw === "typewriter" || raw === "danmaku" ? raw : "danmaku";
  } catch {
    return "danmaku";
  }
}

function loadTab(): DrawerTab {
  try {
    const raw = localStorage.getItem(TAB_KEY) as DrawerTab | null;
    return raw && ["rag", "web", "mode", "feedback", "probe"].includes(raw) ? raw : "rag";
  } catch {
    return "rag";
  }
}

function loadLookId(): string {
  try {
    const raw = localStorage.getItem(LOOK_KEY) ?? "";
    return LIVE2D_MODELS.some((m) => m.id === raw) ? raw : LIVE2D_MODELS[0].id;
  } catch {
    return LIVE2D_MODELS[0].id;
  }
}

function greetingFor(card: CharacterCard | null): string {
  return card?.first_mes?.trim() ?? "";
}

function sessionWithGreeting(session: Session, greeting: string): Session {
  if (session.messages.length > 0 || !greeting) return session;
  const msg: Message = { id: newId("greet"), role: "assistant", content: greeting, createdAt: Date.now(), emotion: "neutral", greeting: true, followUps: [] };
  return { ...session, messages: [msg] };
}

function clipLine(text: string, limit = 96): string {
  const clean = plainText(text);
  return clean.length > limit ? `${clean.slice(0, limit)}…` : clean;
}

type RightTab = "status" | "feedback" | "probe";

export default function App() {
  const initialModel = useMemo(() => loadModelState(), []);
  const [preferences, setPreferences] = useState<Preferences>(() => loadPreferences());
  const [sessions, setSessions] = useState<Session[]>(() => loadSessions());
  const [activeSessionId, setActiveSessionId] = useState<string>(() => loadCurrentSessionId() ?? "");
  const [card, setCard] = useState<CharacterCard | null>(null);
  const [llmConfig, setLlmConfig] = useState<LLMConfig | null>(null);
  const [voiceCaps, setVoiceCaps] = useState<VoiceCapabilities | null>(null);
  const [channels, setChannels] = useState<KnowledgeChannel[]>([]);
  const modelOverride = useMemo<LLMOverride | null>(
    () => (initialModel ? { provider: initialModel.provider, model: initialModel.model, base_url: initialModel.base_url } : null),
    [initialModel],
  );
  const modelSecretRef = useRef(loadModelSecret());

  const [bootLoading, setBootLoading] = useState(true);
  const [serverOnline, setServerOnline] = useState(true);
  const [tab, setTab] = useState<DrawerTab>(() => loadTab());
  const [rightTab, setRightTab] = useState<RightTab>("status");
  const [mode, setMode] = useState<ChatMode>(() => loadMode());
  const [stageHidden, setStageHidden] = useState<boolean>(() => {
    try {
      return localStorage.getItem(HIDE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [lookId, setLookId] = useState<string>(() => loadLookId());

  // 两侧抽屉：「收起来」是常态，只露一枚凸出的标签；悬停或点击（钉住）才滑出来。
  const [leftPinned, setLeftPinned] = useState(false);
  const [leftHover, setLeftHover] = useState(false);
  const [rightPinned, setRightPinned] = useState(false);
  const [rightHover, setRightHover] = useState(false);

  const [input, setInput] = useState("");
  const [useWeb, setUseWeb] = useState(() => loadPreferences().defaultWeb);
  const [busy, setBusy] = useState(false);
  const [say, setSay] = useState("");
  const [emotion, setEmotion] = useState("neutral");
  const [speaking, setSpeaking] = useState(false);
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const [toast, setToast] = useState("");

  const stageRef = useRef<StageHandle>(null);
  const abortRef = useRef<AbortController | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef("");
  const preferencesRef = useRef(preferences);
  preferencesRef.current = preferences;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const activeSessionRef = useRef<Session | undefined>(undefined);
  const cardRef = useRef<CharacterCard | null>(card);
  cardRef.current = card;

  const activeSession = useMemo(() => sessions.find((s) => s.id === activeSessionId), [sessions, activeSessionId]);
  activeSessionRef.current = activeSession;
  const messages = activeSession?.messages ?? [];

  const flash = useCallback((text: string) => {
    setToast(text);
    window.clearTimeout((flash as unknown as { t?: number }).t);
    (flash as unknown as { t?: number }).t = window.setTimeout(() => setToast(""), 2200);
  }, []);

  /* ───── 语音：/voice/tts → Edge 回退 ───── */
  const stopSpeech = useCallback(() => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.onended = null;
      audioRef.current = null;
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = "";
    }
    try {
      window.speechSynthesis?.cancel();
    } catch {
      /* ignore */
    }
    setSpeaking(false);
  }, []);

  const speakMessage = useCallback(
    async (rawText: string, characterId?: string) => {
      const text = plainText(rawText).slice(0, 1600);
      if (!text) return;
      if (speaking) {
        stopSpeech();
        return;
      }
      stopSpeech();
      setSpeaking(true);
      const voice = preferencesRef.current.voice;
      const play = async (blob: Blob): Promise<boolean> => {
        const url = URL.createObjectURL(blob);
        audioUrlRef.current = url;
        const audio = new Audio(url);
        audioRef.current = audio;
        audio.onended = () => stopSpeech();
        audio.onerror = () => stopSpeech();
        try {
          await audio.play();
          return true;
        } catch {
          stopSpeech();
          flash("浏览器阻止了播放，再点一次");
          return false;
        }
      };
      try {
        const { blob } = await synthesizeVoice({
          text,
          characterId,
          voiceId: voiceCaps?.runtime.engine === "edge" ? voice.edgeVoice : undefined,
          speed: voice.speed,
        });
        if (await play(blob)) return;
        return;
      } catch {
        /* 回退 */
      }
      try {
        const isChinese = /[\u3400-\u9fff]/.test(text);
        const blob = await synthesizeEdgeFallback({
          text,
          characterId,
          voiceId: isChinese && !voice.edgeVoice.startsWith("zh") ? "zh-CN-XiaoxiaoNeural" : voice.edgeVoice,
          speed: voice.speed,
        });
        if (!(await play(blob))) return;
      } catch (reason) {
        setSpeaking(false);
        flash(reason instanceof ApiError ? reason.message : "语音服务不可用");
      }
    },
    [flash, speaking, stopSpeech, voiceCaps],
  );

  /* ───── 启动 ───── */
  useEffect(() => {
    let cancelled = false;
    const boot = async () => {
      let nextCard: CharacterCard | null = null;
      try {
        const result = await fetchCharacters();
        if (cancelled) return;
        const aid = result.active_id ?? result.characters[0]?.id ?? null;
        if (aid) nextCard = (await fetchCharacter(aid)).card;
        if (cancelled) return;
        setCard(nextCard);
        setServerOnline(true);
      } catch {
        if (cancelled) return;
        setServerOnline(false);
      }
      let list = loadSessions();
      let target = loadCurrentSessionId() ?? "";
      if (list.length === 0) {
        const fresh = sessionWithGreeting(makeSession(), greetingFor(nextCard));
        list = [fresh];
        target = fresh.id;
      } else {
        if (!list.some((s) => s.id === target)) target = list[0].id;
        list = list.map((s) => (s.id === target ? sessionWithGreeting(s, greetingFor(nextCard)) : s));
        try {
          const remote = await fetchHistory(target);
          list = list.map((s) => (s.id === target ? mergeServerHistory(s, remote.history) : s));
        } catch {
          /* 新会话还没有服务端历史 */
        }
      }
      if (cancelled) return;
      setSessions(list);
      setActiveSessionId(target);
      const current = list.find((s) => s.id === target);
      const last = [...(current?.messages ?? [])].reverse().find((m) => m.role === "assistant" && m.content && !m.pending);
      setSay(last ? clipLine(last.content) : greetingFor(nextCard));
      setEmotion([...(current?.messages ?? [])].reverse().find((m) => m.role === "assistant" && m.emotion)?.emotion ?? "neutral");
      setBootLoading(false);
      void fetchLlmConfig().then(setLlmConfig).catch(() => undefined);
      void fetchVoiceCapabilities().then(setVoiceCaps).catch(() => undefined);
      void fetchChannels().then((r) => setChannels(r.channels ?? [])).catch(() => undefined);
    };
    void boot();
    const interval = window.setInterval(async () => {
      try {
        const r = await fetch("/health", { cache: "no-store" });
        setServerOnline(r.ok);
      } catch {
        setServerOnline(false);
      }
    }, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, []);

  /* ───── 落盘 ───── */
  useEffect(() => {
    const h = window.setTimeout(() => saveSessions(sessions), 260);
    return () => window.clearTimeout(h);
  }, [sessions]);
  useEffect(() => saveCurrentSessionId(activeSessionId || null), [activeSessionId]);
  useEffect(() => savePreferences(preferences), [preferences]);
  useEffect(() => {
    try {
      localStorage.setItem(MODE_KEY, mode);
    } catch { /* ignore */ }
  }, [mode]);
  useEffect(() => {
    try {
      localStorage.setItem(TAB_KEY, tab);
    } catch { /* ignore */ }
  }, [tab]);
  useEffect(() => {
    try {
      localStorage.setItem(LOOK_KEY, lookId);
    } catch { /* ignore */ }
  }, [lookId]);
  useEffect(() => {
    try {
      localStorage.setItem(HIDE_KEY, stageHidden ? "1" : "0");
    } catch { /* ignore */ }
  }, [stageHidden]);
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      stopSpeech();
    };
  }, [stopSpeech]);

  /* ───── Esc 收抽屉 ───── */
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (leftPinned) setLeftPinned(false);
      if (rightPinned) setRightPinned(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [leftPinned, rightPinned]);

  /* ───── 通道 ───── */
  const toggleChannel = useCallback(
    async (name: string, enabled: boolean) => {
      const next = channels.filter((c) => (c.name === name ? enabled : c.enabled)).map((c) => c.name);
      try {
        const res = await saveChannels(next);
        setChannels(res.channels ?? []);
      } catch (reason) {
        flash(reason instanceof Error ? reason.message : "更新通道失败");
      }
    },
    [channels, flash],
  );

  /* ───── 会话 ───── */
  const patchAssistant = useCallback((sessionId: string, assistantId: string, patch: Partial<Message>, touch = false) => {
    setSessions((current) =>
      current.map((s) =>
        s.id === sessionId
          ? {
              ...s,
              updatedAt: touch ? Date.now() : s.updatedAt,
              messages: s.messages.map((m) => (m.id === assistantId ? { ...m, ...patch } : m)),
            }
          : s,
      ),
    );
  }, []);

  const startNew = useCallback(() => {
    if (busyRef.current) {
      abortRef.current?.abort();
      abortRef.current = null;
      setBusy(false);
    }
    stopSpeech();
    const fresh = sessionWithGreeting(makeSession(), greetingFor(cardRef.current));
    setSessions((c) => [fresh, ...c]);
    setActiveSessionId(fresh.id);
    setInput("");
    setUseWeb(preferencesRef.current.defaultWeb);
    setSay(greetingFor(cardRef.current));
    setEmotion("neutral");
    setFocusKey(null);
  }, [stopSpeech]);

  const sendMessage = useCallback(
    async (rawOverride?: string) => {
      const raw = (rawOverride ?? input).trim();
      if (!raw || busyRef.current) return;
      const current = activeSessionRef.current;
      if (!current) return;
      const sessionId = current.id;
      const now = Date.now();
      const userMessage: Message = { id: newId("u"), role: "user", content: raw, createdAt: now };
      const assistantId = newId("a");
      const assistantMessage: Message = { id: assistantId, role: "assistant", content: "", createdAt: now + 1, pending: true };
      setSessions((list) =>
        list.map((s) => {
          if (s.id !== sessionId) return s;
          const hadUser = s.messages.some((m) => m.role === "user");
          return {
            ...s,
            title: hadUser ? s.title : deriveTitle(raw),
            updatedAt: now,
            messages: [...s.messages, userMessage, assistantMessage],
          };
        }),
      );
      setInput("");
      setBusy(true);
      setFocusKey(null);
      setSay("");
      setEmotion("neutral");
      stopSpeech();
      const controller = new AbortController();
      abortRef.current = controller;

      let streamed = "";
      let finalEmotion = "neutral";
      let finalScore = 0;
      const streamFlush = createFrameCoalescer(() => patchAssistant(sessionId, assistantId, { content: streamed }));
      const doneState: { value: { follow_ups?: string[]; live2d?: { expression?: string | null; motion?: string | null; priority?: number | null } | null } | null } = { value: null };
      let failure: string | null = null;
      let outcome: Awaited<ReturnType<typeof streamChat>> | null = null;
      try {
        const llm: LLMOverride | undefined = modelOverride ? { ...modelOverride, api_key: modelSecretRef.current || undefined } : undefined;
        outcome = await streamChat(
          {
            session_id: sessionId,
            message: raw,
            character_id: "wu_ming_zhe",
            temperature: preferencesRef.current.temperature,
            use_web: useWeb,
            llm,
          },
          {
            onChunk(text) {
              streamed += text;
              streamFlush.notify();
            },
            onEmotion(next, score) {
              finalEmotion = next;
              finalScore = score;
              setEmotion(next);
              stageRef.current?.applyEmotion(next, score);
            },
            onMotion(motion) {
              stageRef.current?.playMotion(motion, 2);
            },
            onDone(payload) {
              doneState.value = payload;
            },
          },
          controller.signal,
        );
        if (!outcome.userAborted && outcome.timedOut) failure = "等得有些久，先停在这里。";
        else if (!outcome.userAborted && !outcome.receivedDone && streamed.trim()) failure = "回复似乎中途断了，已保留收到的部分。";
      } catch (reason) {
        failure = reason instanceof Error ? reason.message : "生成回复时出错，请重试。";
      } finally {
        streamFlush.cancel();
      }
      const wasAborted = !!outcome?.userAborted;
      const hasText = streamed.trim().length > 0;
      if (!wasAborted && !failure && !hasText) failure = "这一次没有等到回复。";
      patchAssistant(
        sessionId,
        assistantId,
        {
          content: streamed,
          pending: false,
          stopped: wasAborted,
          error: failure ?? undefined,
          emotion: !failure || hasText ? finalEmotion : undefined,
          emotionScore: finalScore,
          followUps: failure || wasAborted ? [] : (doneState.value?.follow_ups ?? []).slice(0, 4),
          live2d: doneState.value?.live2d ?? null,
        },
        true,
      );
      if (abortRef.current === controller) {
        abortRef.current = null;
        setBusy(false);
      }
      if (wasAborted) {
        if (hasText) setSay(clipLine(streamed));
      } else if (failure) {
        flash(failure);
      } else {
        setServerOnline(true);
        if (streamed.trim()) setSay(clipLine(streamed, 96));
        setEmotion(finalEmotion);
        stageRef.current?.applyEmotion(finalEmotion, finalScore);
        if (doneState.value?.live2d?.expression) stageRef.current?.playExpression(doneState.value.live2d.expression);
        if (preferencesRef.current.voice.autoSpeak && !preferencesRef.current.muted) void speakMessage(streamed, "wu_ming_zhe");
      }
    },
    [flash, input, modelOverride, patchAssistant, speakMessage, stopSpeech, useWeb],
  );

  const stopGeneration = useCallback(() => abortRef.current?.abort(), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        startNew();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [startNew]);

  const dmItems = useMemo(() => buildDanmaku(messages), [messages]);
  const charName = card ? primaryName(card.name) : "无名者";
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant" && m.content.trim() && !m.pending && !m.error);

  if (bootLoading) {
    return (
      <div className="boot" role="status">
        <span className="boot-dot" />
        <b>Lunaria</b>
      </div>
    );
  }

  return (
    <div className={`v4 mode-${mode} ${preferences.reduceMotion ? "reduce-motion" : ""}`}>
      <InkCursor enabled={!preferences.reduceMotion} />
      <GlassLight enabled={!preferences.reduceMotion} />

      <header className="top glass">
        <b className="top-name">Lunaria</b>
        <span className="top-title">{activeSession?.title ?? "新对话"}</span>
        <span className="top-gap" />
        {mode === "danmaku" && focusKey && (
          <button type="button" className="txt" onClick={() => setFocusKey(null)}>
            取消放大
          </button>
        )}
        <button type="button" className="txt" onClick={startNew} title="Ctrl+K">
          新对话
        </button>
      </header>

      <main className="mid">
        <h1>
          {charName}
          <span>{emotionText(emotion)}</span>
        </h1>
        <StageWindow
          ref={stageRef}
          modelId={lookId}
          onModelChange={(id) => {
            setLookId(id);
          }}
          hidden={stageHidden}
          onHide={() => setStageHidden(true)}
          onShow={() => setStageHidden(false)}
          onCapabilities={(_caps: StageCapabilities | null) => undefined}
          onInteractLine={setSay}
          say={say}
          speaking={speaking}
        />
      </main>

      <section className={`flow flow-${mode} glass`} aria-label="消息">
        <div className="flow-tabs" role="tablist" aria-label="消息形态">
          {(["danmaku", "list", "typewriter"] as ChatMode[]).map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={mode === id}
              className={mode === id ? "is-active" : ""}
              onClick={() => {
                setMode(id);
                setFocusKey(null);
              }}
            >
              {id === "danmaku" ? "弹幕" : id === "list" ? "书页" : "打字机"}
            </button>
          ))}
          <span className="flow-count">{mode === "danmaku" ? `${dmItems.length} 弹` : ""}</span>
        </div>
        <div className="flow-body">
          {mode === "danmaku" ? (
            <DanmakuLayer items={dmItems} focusedKey={focusKey} onFocus={setFocusKey} />
          ) : (
            <MessageDeck messages={messages} mode={mode} characterName={charName} />
          )}
        </div>
        <Composer
          value={input}
          onChange={setInput}
          onSend={() => void sendMessage()}
          onStop={stopGeneration}
          busy={busy}
          placeholder={busy ? "正在落字…" : `写给${charName}…`}
        />
      </section>

      <LeftRail
        className={`${leftPinned || leftHover ? "is-open" : ""} ${leftPinned ? "is-pinned" : ""}`}
        tab={tab}
        onTab={setTab}
        channels={channels}
        onToggleChannel={(n, e) => void toggleChannel(n, e)}
        useWeb={useWeb}
        onUseWebChange={setUseWeb}
        mode={mode}
        onModeChange={(next) => {
          setMode(next);
          setFocusKey(null);
        }}
        preferences={preferences}
        onPreferencesChange={(patch) => setPreferences((p) => ({ ...p, ...patch }))}
        pinned={leftPinned}
        onTogglePin={() => setLeftPinned((v) => !v)}
        onHoverChange={setLeftHover}
      />

      <RightRail
        className={`${rightPinned || rightHover ? "is-open" : ""} ${rightPinned ? "is-pinned" : ""}`}
        config={llmConfig}
        voice={voiceCaps}
        useWeb={useWeb}
        serverOnline={serverOnline}
        emotionLabel={emotionText(emotion)}
        lookName={LIVE2D_MODELS.find((m) => m.id === lookId)?.name ?? "—"}
        speaking={speaking}
        canSpeak={!!lastAssistant}
        onToggleWeb={() => setUseWeb((v) => !v)}
        onSpeak={() => {
          if (lastAssistant) void speakMessage(lastAssistant.content, "wu_ming_zhe");
        }}
        pinned={rightPinned}
        onTogglePin={() => setRightPinned((v) => !v)}
        onHoverChange={setRightHover}
        tab={rightTab}
        onTab={setRightTab}
      />

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </div>
  );
}
