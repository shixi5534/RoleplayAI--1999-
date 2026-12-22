import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, LoaderCircle, MoonStar, X } from "lucide-react";
import { Sidebar } from "./components/Sidebar";
import { Stage, type InteractPayload } from "./components/Stage";
import { ChatPanel } from "./components/ChatPanel";
import { ToastHost, type ToastItem } from "./components/ToastHost";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { DrawerCrashScreen, ErrorBoundary } from "./components/ErrorBoundary";
import { SceneCursor } from "./components/SceneCursor";
import type { Live2DHandle } from "./components/Live2DStage";

// The five workshop drawers are only needed after the visitor opens one. They
// are by far the heaviest components after the chat surface, so load them on
// demand: the first paint ships less JavaScript and a drawer opens with a
// short, local chunk fetch instead.
const CharacterDrawer = lazy(() =>
  import("./components/CharacterDrawer").then((module) => ({ default: module.CharacterDrawer })),
);
const KnowledgeDrawer = lazy(() =>
  import("./components/KnowledgeDrawer").then((module) => ({ default: module.KnowledgeDrawer })),
);
const ModelDrawer = lazy(() =>
  import("./components/ModelDrawer").then((module) => ({ default: module.ModelDrawer })),
);
const VoiceDrawer = lazy(() =>
  import("./components/VoiceDrawer").then((module) => ({ default: module.VoiceDrawer })),
);
const SettingsDrawer = lazy(() =>
  import("./components/SettingsDrawer").then((module) => ({ default: module.SettingsDrawer })),
);
// 造型衣橱：三套 Live2D 立绘 + 三只 Spine 小人的陈列/换装台，同样只在打开时加载。
const LooksDrawer = lazy(() =>
  import("./components/LooksDrawer").then((module) => ({ default: module.LooksDrawer })),
);
import type {
  CharacterCard,
  CharacterSummary,
  DrawerName,
  LLMConfig,
  LLMOverride,
  Live2DResult,
  Message,
  Preferences,
  Session,
  VoiceCapabilities,
} from "./types";
import type { StageCapabilities, StageLook } from "./lib/model-catalog";
import { DEFAULT_LOOK } from "./lib/model-catalog";
import {
  ApiError,
  clearServerMemory,
  fetchAudio8Status,
  fetchCharacter,
  fetchCharacters,
  fetchHistory,
  fetchLlmConfig,
  fetchVoiceCapabilities,
  stopVoiceSynthesis,
  streamChat,
  synthesizeEdgeFallback,
  synthesizeVoice,
  transcribeAudio,
} from "./lib/api";
import {
  DEFAULT_PREFERENCES,
  loadCurrentSessionId,
  loadLook,
  loadModelSecret,
  loadModelState,
  loadPreferences,
  loadSessions,
  makeSession,
  mergeServerHistory,
  saveCurrentSessionId,
  saveLook,
  saveModelSecret,
  saveModelState,
  savePreferences,
  saveSessions,
} from "./lib/storage";
import {
  deriveTitle,
  newId,
  plainText,
  sessionToMarkdown,
} from "./lib/utils";
import { createFrameCoalescer } from "./lib/frame-coalescer";

interface ConfirmDialogState {
  title: string;
  message: string;
  label: string;
  tone?: "danger" | "normal";
  action: () => void | Promise<void>;
}

function greetingFor(card: CharacterCard | null): string {
  return card?.first_mes?.trim() ?? "";
}

function makeGreeting(content: string): Message {
  return {
    id: newId("greet"),
    role: "assistant",
    content,
    createdAt: Date.now(),
    emotion: "neutral",
    greeting: true,
    followUps: [],
  };
}

function sessionWithGreeting(session: Session, greeting: string): Session {
  if (session.messages.length > 0 || !greeting) return session;
  return { ...session, messages: [makeGreeting(greeting)] };
}

function lastStageLine(session: Session | undefined, fallback: string): string {
  if (!session) return fallback;
  const lastAssistant = [...session.messages]
    .reverse()
    .find((message) => message.role === "assistant" && message.content && !message.pending && !message.error);
  if (!lastAssistant) return fallback;
  const text = plainText(lastAssistant.content);
  return text.length > 130 ? `${text.slice(0, 130)}…` : text;
}

function downloadBlob(content: string, filename: string, type: string): void {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function safeFilename(title: string): string {
  return title.replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 48) || "lunaria-chat";
}

export default function App() {
  const initialModel = useMemo(() => loadModelState(), []);
  const [preferences, setPreferences] = useState<Preferences>(() => loadPreferences());
  const [sessions, setSessions] = useState<Session[]>(() => loadSessions());
  const [activeSessionId, setActiveSessionId] = useState<string>(() => loadCurrentSessionId() ?? "");
  const [characters, setCharacters] = useState<CharacterSummary[]>([]);
  const [activeCharacterId, setActiveCharacterId] = useState<string | null>(null);
  const [card, setCard] = useState<CharacterCard | null>(null);
  const [llmConfig, setLlmConfig] = useState<LLMConfig | null>(null);
  const [llmConfigLoading, setLlmConfigLoading] = useState(false);
  const [modelOverride, setModelOverride] = useState<LLMOverride | null>(() =>
    initialModel
      ? { provider: initialModel.provider, model: initialModel.model, base_url: initialModel.base_url }
      : null,
  );
  const modelSecretRef = useRef<string>(loadModelSecret());
  const voiceCapsRef = useRef<VoiceCapabilities | null>(null);
  const audio8OnlineRef = useRef<boolean | null>(null);

  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState("");
  const [serverOnline, setServerOnline] = useState(true);
  const [drawer, setDrawer] = useState<DrawerName>(null);
  // 「这个面板没能打开」回退里的「再试一次」：递增它会让抽屉的错误边界清掉错误并重挂。
  const [drawerRetry, setDrawerRetry] = useState(0);
  // 舞台造型（三套 Live2D / 三只 Spine 小人）与当前造型上报的真实能力（神情/动作清单）。
  const [look, setLook] = useState<StageLook>(() => loadLook());
  const [capabilities, setCapabilities] = useState<StageCapabilities | null>(null);
  const [immersive, setImmersive] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const [input, setInput] = useState("");
  const [useWeb, setUseWeb] = useState(() => loadPreferences().defaultWeb);
  const [busy, setBusy] = useState(false);
  const [stageLine, setStageLine] = useState("");
  const [emotion, setEmotion] = useState("neutral");
  const [speaking, setSpeaking] = useState(false);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogState | null>(null);

  const l2dRef = useRef<Live2DHandle>(null);
  const abortRef = useRef<AbortController | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef("");
  /** 朗读的运行号与在途请求：停止时递增 / 中止，合成完成后才回来的音频据此丢弃。 */
  const speechRunRef = useRef(0);
  const speechAbortRef = useRef<AbortController | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);
  const recordStreamRef = useRef<MediaStream | null>(null);
  const preferencesRef = useRef(preferences);
  preferencesRef.current = preferences;
  const activeSessionRef = useRef<Session | undefined>(undefined);
  const activeCharacterRef = useRef<string | null>(activeCharacterId);
  activeCharacterRef.current = activeCharacterId;
  const cardRef = useRef<CharacterCard | null>(card);
  cardRef.current = card;
  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;

  const activeSession = useMemo(
    () => sessions.find((session) => session.id === activeSessionId),
    [sessions, activeSessionId],
  );
  activeSessionRef.current = activeSession;
  const messages = activeSession?.messages ?? [];
  const lastMessage = messages[messages.length - 1];
  const followUps =
    lastMessage && lastMessage.role === "assistant" && !lastMessage.pending && !lastMessage.error
      ? lastMessage.followUps ?? []
      : [];

  const notify = useCallback((message: string, tone: "info" | "success" | "error" = "info") => {
    const id = newId("toast");
    setToasts((current) => [...current.slice(-3), { id, message, tone }]);
    window.setTimeout(() => {
      setToasts((current) => current.filter((item) => item.id !== id));
    }, tone === "error" ? 6500 : 4200);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((current) => current.filter((item) => item.id !== id));
  }, []);

  const stopSpeech = useCallback(() => {
    // Invalidate any in-flight synthesis first: its continuation checks the run
    // id after every await, so audio that finishes generating after the visitor
    // pressed stop is never played, and the pending request is aborted at the
    // source instead of being left to complete.
    speechRunRef.current += 1;
    speechAbortRef.current?.abort();
    speechAbortRef.current = null;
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
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* Speech synthesis may be unavailable in embedded webviews. */
      }
    }
    setSpeaking(false);
  }, []);

  const browserSpeakFallback = useCallback(
    (text: string): boolean => {
      if (typeof window === "undefined" || !("speechSynthesis" in window)) return false;
      try {
        const utterance = new SpeechSynthesisUtterance(text);
        const isChinese = /[\u3400-\u9fff]/.test(text);
        utterance.lang = isChinese ? "zh-CN" : "en-US";
        utterance.rate = Math.min(1.6, Math.max(0.5, preferencesRef.current.voice.speed));
        utterance.pitch = 1;
        utterance.onstart = () => setSpeaking(true);
        utterance.onend = () => setSpeaking(false);
        utterance.onerror = () => setSpeaking(false);
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(utterance);
        return true;
      } catch {
        return false;
      }
    },
    [],
  );

  const speakMessage = useCallback(
    async (rawText: string) => {
      const text = plainText(rawText).slice(0, 1600);
      if (!text) return;
      if (preferencesRef.current.muted) {
        notify("舞台已静音，可在声音工坊或舞台底部取消静音", "info");
        return;
      }
      if (speaking) {
        stopSpeech();
        return;
      }
      // stopSpeech() bumps the run id; capturing it *after* that call gives this
      // run its own id, and every continuation below compares against it.
      stopSpeech();
      const runId = speechRunRef.current;
      const controller = new AbortController();
      speechAbortRef.current = controller;
      const isCurrent = () => runId === speechRunRef.current;
      setSpeaking(true);
      const caps = voiceCapsRef.current;
      const voice = preferencesRef.current.voice;
      let played = false;
      let playbackBlocked = false;
      let lastError: unknown = null;

      const playBlob = async (blob: Blob): Promise<"played" | "blocked" | "stopped"> => {
        if (!isCurrent()) return "stopped";
        if (preferencesRef.current.muted) {
          stopSpeech();
          return "blocked";
        }
        const url = URL.createObjectURL(blob);
        audioUrlRef.current = url;
        const audio = new Audio(url);
        audioRef.current = audio;
        audio.onended = () => stopSpeech();
        audio.onerror = () => {
          if (!isCurrent()) return;
          stopSpeech();
          notify("音频已生成，但浏览器没有成功播放", "error");
        };
        try {
          await audio.play();
          return "played";
        } catch {
          // play() rejects when pause() interrupted it — the visitor stopped
          // playback, which is not an autoplay problem.
          if (!isCurrent()) return "stopped";
          stopSpeech();
          notify("请先点一下页面，让浏览器允许播放声音", "info");
          return "blocked";
        }
      };

      // Skip a known-offline local Audio8 service instead of making the user
      // wait for its connection timeout. If its health is unknown, the normal
      // plan gets the first chance and we recover on failure below.
      const primaryOffline = caps?.runtime.engine === "audio8" && audio8OnlineRef.current === false;
      if (!primaryOffline) {
        try {
          const { blob } = await synthesizeVoice({
            text,
            characterId: activeCharacterRef.current ?? undefined,
            voiceId: caps?.runtime.engine === "edge" ? voice.edgeVoice : undefined,
            speed: voice.speed,
            signal: controller.signal,
          });
          if (!isCurrent()) return;
          const state = await playBlob(blob);
          if (state === "stopped" || !isCurrent()) return;
          if (state === "played") played = true;
          else playbackBlocked = true;
        } catch (reason) {
          if (!isCurrent()) return;
          lastError = reason;
        }
      }

      // The persisted plan may point at a local GPU process that is not
      // running (or use a language whose voice is unavailable). Recover with
      // Edge's online voice, matching the chosen voice to the reply's language,
      // before falling back to the browser's speech engine.
      if (!played && !playbackBlocked) {
        try {
          const isChinese = /[\u3400-\u9fff]/.test(text);
          let edgeVoice = voice.edgeVoice;
          if (isChinese && !edgeVoice.startsWith("zh")) edgeVoice = "zh-CN-XiaoxiaoNeural";
          if (!isChinese && !edgeVoice.startsWith("en")) edgeVoice = "en-US-AriaNeural";
          const blob = await synthesizeEdgeFallback({
            text,
            characterId: activeCharacterRef.current ?? undefined,
            voiceId: edgeVoice,
            speed: voice.speed,
            signal: controller.signal,
          });
          if (!isCurrent()) return;
          const state = await playBlob(blob);
          if (state === "stopped" || !isCurrent()) return;
          if (state === "played") played = true;
          else playbackBlocked = true;
        } catch (reason) {
          if (!isCurrent()) return;
          lastError = reason;
        }
      }

      if (playbackBlocked) return;
      if (!played) {
        setSpeaking(false);
        void stopVoiceSynthesis();
        const fallbackDetail = lastError instanceof ApiError ? lastError.message : "声音服务不可用";
        const started = browserSpeakFallback(text);
        if (started) {
          notify("角色原声暂不可用，已改用浏览器朗读", "info");
        } else {
          notify(
            `朗读没有成功：${fallbackDetail.length > 72 ? `${fallbackDetail.slice(0, 72)}…` : fallbackDetail}`,
            "error",
          );
        }
      }
    },
    [speaking, stopSpeech, notify, browserSpeakFallback],
  );

  const refreshVoiceCaps = useCallback(async () => {
    try {
      const [caps, status] = await Promise.all([
        fetchVoiceCapabilities(),
        fetchAudio8Status().catch(() => null),
      ]);
      voiceCapsRef.current = caps;
      audio8OnlineRef.current = status?.probe?.online ?? null;
    } catch {
      /* Voice is optional; boot continues if its capability endpoint is down. */
    }
  }, []);

  const handleVoiceCapabilities = useCallback((caps: VoiceCapabilities) => {
    voiceCapsRef.current = caps;
    void fetchAudio8Status()
      .then((status) => {
        audio8OnlineRef.current = status?.probe?.online ?? null;
      })
      .catch(() => {
        /* Health is only an optimization hint; synthesis failure still falls back. */
      });
  }, []);

  const refreshLlmConfig = useCallback(async () => {
    setLlmConfigLoading(true);
    try {
      const config = await fetchLlmConfig();
      setLlmConfig(config);
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "读取思考引擎配置失败", "error");
    } finally {
      setLlmConfigLoading(false);
    }
  }, [notify]);

  // Boot: load the active character, restore the last local session, then
  // reconcile it with the backend's durable conversation history.
  useEffect(() => {
    let cancelled = false;
    const boot = async () => {
      let nextCard: CharacterCard | null = null;
      try {
        const result = await fetchCharacters();
        if (cancelled) return;
        setCharacters(result.characters);
        const aid = result.active_id ?? result.characters[0]?.id ?? null;
        setActiveCharacterId(aid);
        if (aid) nextCard = (await fetchCharacter(aid)).card;
        if (cancelled) return;
        setCard(nextCard);
        setServerOnline(true);
      } catch (reason) {
        if (cancelled) return;
        setServerOnline(false);
        setBootError(reason instanceof Error ? reason.message : "无法连接到角色服务");
      }

      const greeting = greetingFor(nextCard);
      let list = loadSessions();
      let target = loadCurrentSessionId() ?? "";
      if (list.length === 0) {
        const fresh = sessionWithGreeting(makeSession(), greeting);
        list = [fresh];
        target = fresh.id;
      } else {
        if (!list.some((session) => session.id === target)) target = list[0].id;
        list = list.map((session) =>
          session.id === target ? sessionWithGreeting(session, greeting) : session,
        );
        if (target && serverOnline) {
          // `serverOnline` here is still the initial value; the fetch is safe
          // to attempt either way, and an error simply keeps local messages.
          try {
            const remote = await fetchHistory(target);
            list = list.map((session) =>
              session.id === target ? mergeServerHistory(session, remote.history) : session,
            );
          } catch {
            /* A new session has no file yet; local history stays authoritative. */
          }
        }
      }
      if (cancelled) return;
      setSessions(list);
      setActiveSessionId(target);
      const current = list.find((session) => session.id === target);
      setStageLine(lastStageLine(current, greeting));
      const lastAssistant = [...(current?.messages ?? [])]
        .reverse()
        .find((message) => message.role === "assistant" && message.emotion);
      setEmotion(lastAssistant?.emotion ?? "neutral");

      void refreshLlmConfig();
      void refreshVoiceCaps();
      setBootLoading(false);
    };
    void boot();
    const interval = window.setInterval(async () => {
      try {
        const response = await fetch("/health", { cache: "no-store" });
        setServerOnline(response.ok);
      } catch {
        setServerOnline(false);
      }
    }, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
    // Boot intentionally runs once; callbacks only touch refs and state setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist conversations with a trailing debounce: while a reply is streaming
  // the session array changes every animation frame, and serialising the whole
  // history into localStorage on each frame blocks the main thread. A pending
  // write is flushed when the tab is hidden or closed so nothing is lost.
  useEffect(() => {
    const handle = window.setTimeout(() => saveSessions(sessions), 260);
    return () => window.clearTimeout(handle);
  }, [sessions]);

  useEffect(() => {
    const flush = () => saveSessions(sessionsRef.current);
    const onVisibility = () => {
      if (document.visibilityState === "hidden") flush();
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onVisibility);
      flush();
    };
  }, []);

  useEffect(() => {
    saveCurrentSessionId(activeSessionId || null);
  }, [activeSessionId]);

  useEffect(() => {
    savePreferences(preferences);
  }, [preferences]);

  useEffect(() => {
    saveLook(look);
  }, [look]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      stopSpeech();
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        try {
          recorderRef.current.stop();
        } catch {
          /* Ignore teardown race. */
        }
      }
      recordStreamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, [stopSpeech]);

  // ── Session management ─────────────────────────────────────

  const mutateSession = useCallback(
    (sessionId: string, updater: (session: Session) => Session) => {
      setSessions((current) =>
        current.map((session) => (session.id === sessionId ? updater(session) : session)),
      );
    },
    [],
  );

  const patchAssistant = useCallback(
    (sessionId: string, assistantId: string, patch: Partial<Message>, touch = false) => {
      mutateSession(sessionId, (session) => ({
        ...session,
        updatedAt: touch ? Date.now() : session.updatedAt,
        messages: session.messages.map((message) =>
          message.id === assistantId ? { ...message, ...patch } : message,
        ),
      }));
    },
    [mutateSession],
  );

  const startNewSessionFor = useCallback(
    (nextCard: CharacterCard | null): Session => {
      const fresh = sessionWithGreeting(makeSession(), greetingFor(nextCard));
      setSessions((current) => [fresh, ...current]);
      setActiveSessionId(fresh.id);
      setInput("");
      setUseWeb(preferencesRef.current.defaultWeb);
      setStageLine(greetingFor(nextCard));
      setEmotion("neutral");
      return fresh;
    },
    [],
  );

  const handleNewSession = useCallback(() => {
    setMobileNavOpen(false);
    if (busy) {
      abortRef.current?.abort();
      abortRef.current = null;
      setBusy(false);
    }
    const current = activeSessionRef.current;
    const hasUser = current?.messages.some((message) => message.role === "user");
    if (!hasUser && current) {
      const withGreeting = sessionWithGreeting(current, greetingFor(cardRef.current));
      if (withGreeting !== current) {
        setSessions((list) => list.map((item) => (item.id === current.id ? withGreeting : item)));
      }
      setStageLine(greetingFor(cardRef.current) || lastStageLine(withGreeting, greetingFor(cardRef.current)));
      setEmotion("neutral");
      setInput("");
      setUseWeb(preferencesRef.current.defaultWeb);
      return;
    }
    stopSpeech();
    startNewSessionFor(cardRef.current);
  }, [busy, startNewSessionFor, stopSpeech]);

  const handleSelectSession = useCallback(
    async (id: string) => {
      if (id === activeSessionId) return;
      if (busy) {
        abortRef.current?.abort();
        abortRef.current = null;
        setBusy(false);
      }
      stopSpeech();
      setMobileNavOpen(false);
      setActiveSessionId(id);
      setInput("");
      const local = sessions.find((session) => session.id === id);
      setStageLine(lastStageLine(local, greetingFor(cardRef.current)));
      const lastAssistant = [...(local?.messages ?? [])]
        .reverse()
        .find((message) => message.role === "assistant" && message.emotion);
      setEmotion(lastAssistant?.emotion ?? "neutral");
      if (!local) return;
      try {
        const remote = await fetchHistory(id);
        const merged = mergeServerHistory(local, remote.history);
        if (merged !== local) {
          setSessions((current) => current.map((session) => (session.id === id ? merged : session)));
          setStageLine(lastStageLine(merged, greetingFor(cardRef.current)));
        }
      } catch {
        /* New sessions may not have a server-side history file yet. */
      }
    },
    [activeSessionId, busy, sessions, stopSpeech],
  );

  const handleDeleteSession = useCallback(
    (id: string) => {
      const deletingCurrent = id === activeSessionId;
      if (deletingCurrent && busy) {
        abortRef.current?.abort();
        abortRef.current = null;
        setBusy(false);
      }
      void clearServerMemory(id).catch(() => undefined);
      const remaining = sessions.filter((session) => session.id !== id);
      if (remaining.length === 0) {
        const fresh = sessionWithGreeting(makeSession(), greetingFor(cardRef.current));
        setSessions([fresh]);
        setActiveSessionId(fresh.id);
        setStageLine(greetingFor(cardRef.current));
        setEmotion("neutral");
        setInput("");
      } else {
        setSessions(remaining);
        if (deletingCurrent) {
          const next = [...remaining].sort((a, b) => b.updatedAt - a.updatedAt)[0];
          setActiveSessionId(next.id);
          setStageLine(lastStageLine(next, greetingFor(cardRef.current)));
          const lastAssistant = [...next.messages]
            .reverse()
            .find((message) => message.role === "assistant" && message.emotion);
          setEmotion(lastAssistant?.emotion ?? "neutral");
          setInput("");
        }
      }
      notify("已删除这段夜谈", "success");
    },
    [activeSessionId, busy, sessions, notify],
  );

  // ── Character management ───────────────────────────────────

  const handleCharacterChanged = useCallback(async () => {
    try {
      const result = await fetchCharacters();
      setCharacters(result.characters);
      const nextActive = result.active_id ?? result.characters[0]?.id ?? null;
      const previousActive = activeCharacterRef.current;
      let nextCard: CharacterCard | null = null;
      if (nextActive) nextCard = (await fetchCharacter(nextActive)).card;
      setActiveCharacterId(nextActive);
      setCard(nextCard);
      if (nextActive && nextActive !== previousActive) {
        if (busy) {
          abortRef.current?.abort();
          abortRef.current = null;
          setBusy(false);
        }
        stopSpeech();
        startNewSessionFor(nextCard);
      } else {
        const current = activeSessionRef.current;
        const onlyGreeting =
          current && !current.messages.some((message) => !message.greeting || message.role === "user");
        const nextGreeting = greetingFor(nextCard);
        if (onlyGreeting && current && nextGreeting) {
          setSessions((currentList) =>
            currentList.map((session) =>
              session.id === current.id
                ? {
                    ...session,
                    messages: session.messages.map((message) =>
                      message.greeting ? { ...message, content: nextGreeting } : message,
                    ),
                  }
                : session,
            ),
          );
          setStageLine(nextGreeting);
        }
      }
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "刷新角色列表失败", "error");
    }
  }, [busy, notify, startNewSessionFor, stopSpeech]);

  // ── Sending and streaming ──────────────────────────────────

  const sendMessage = useCallback(
    async (
      rawOverride?: string,
      options?: { reuseUserId?: string; replaceAssistantId?: string },
    ) => {
      const raw = (rawOverride ?? input).trim();
      if (!raw || busy) return;
      if (raw.length > 4000) {
        notify("这段话有些长，请分成几次慢慢说", "error");
        return;
      }
      const current = activeSessionRef.current;
      if (!current) return;
      const sessionId = current.id;
      const now = Date.now();
      const userMessage: Message = options?.reuseUserId
        ? current.messages.find((message) => message.id === options.reuseUserId) ?? {
            id: newId("u"),
            role: "user",
            content: raw,
            createdAt: now,
          }
        : { id: newId("u"), role: "user", content: raw, createdAt: now };
      const assistantId = newId("a");
      const assistantMessage: Message = {
        id: assistantId,
        role: "assistant",
        content: "",
        createdAt: now + 1,
        pending: true,
      };

      setSessions((list) =>
        list.map((session) => {
          if (session.id !== sessionId) return session;
          let existing = session.messages.filter(
            (message) =>
              message.id !== options?.replaceAssistantId &&
              !(options?.reuseUserId && message.id === options.reuseUserId),
          );
          existing = [...existing, userMessage, assistantMessage];
          const hadUserBefore = session.messages.some((message) => message.role === "user") &&
            !options?.reuseUserId;
          return {
            ...session,
            title: hadUserBefore || options?.reuseUserId ? session.title : deriveTitle(raw),
            updatedAt: now,
            messages: existing,
          };
        }),
      );
      setInput("");
      setBusy(true);
      setStageLine("");
      setEmotion("neutral");
      stopSpeech();
      const controller = new AbortController();
      abortRef.current = controller;

      let streamed = "";
      let finalEmotion = "neutral";
      let finalScore = 0;
      // Stream chunks arrive per token. Coalesce them into one state flush per
      // animation frame instead of re-rendering the whole conversation (and
      // re-parsing Markdown) for every token.
      const streamFlush = createFrameCoalescer(() => {
        patchAssistant(sessionId, assistantId, { content: streamed });
      });
      const doneState: {
        value: { follow_ups?: string[]; live2d?: Live2DResult | null } | null;
      } = { value: null };
      let failure: string | null = null;
      let outcome: Awaited<ReturnType<typeof streamChat>> | null = null;
      try {
        const llm: LLMOverride | undefined = modelOverride
          ? { ...modelOverride, api_key: modelSecretRef.current || undefined }
          : undefined;
        outcome = await streamChat(
          {
            session_id: sessionId,
            message: raw,
            character_id: activeCharacterRef.current ?? undefined,
            temperature: preferencesRef.current.temperature,
            use_web: useWeb,
            llm,
          },
          {
            onChunk(text) {
              streamed += text;
              streamFlush.notify();
            },
            onEmotion(nextEmotion, score) {
              finalEmotion = nextEmotion;
              finalScore = score;
              setEmotion(nextEmotion);
              l2dRef.current?.applyEmotion(nextEmotion, score);
            },
            onMotion(motion) {
              l2dRef.current?.playMotion(motion, 2);
            },
            onDone(payload) {
              doneState.value = payload;
              if (payload.live2d?.expression) {
                // The emotion event normally drives this; this covers a done
                // payload that carries a motion-only fallback.
                // ⚠️ 2026-12-15：原来这里只调 playMotion——带着 expression 却
                // 从不去应用表情（Live2DStage 的 motion 只影响动作）→ done 里的
                // 表情映射永远不生效。action 先表情后动作（与 interact 同序）。
                l2dRef.current?.playExpression(payload.live2d.expression);
                if (payload.live2d.motion) {
                  l2dRef.current?.playMotion(payload.live2d.motion, payload.live2d.priority ?? 2);
                }
              }
            },
          },
          controller.signal,
        );
        // `receivedDone` wins over `timedOut`: a reply the server finished is
        // complete even if the socket lingered afterwards.
        if (!outcome.userAborted && outcome.timedOut && !outcome.receivedDone) {
          failure = "等待回复的时间有些久，这次先停在这里。可以再试一次。";
        } else if (!outcome.userAborted && !outcome.receivedDone && streamed.trim()) {
          failure = "回复似乎在传输中断了，已保留收到的部分。";
        }
      } catch (reason) {
        failure = reason instanceof Error ? reason.message : "生成回复时出现了问题，请稍后重试。";
      } finally {
        // A frame may still be queued; drop it — the final patch below writes
        // the authoritative message state.
        streamFlush.cancel();
      }

      const wasAborted = !!outcome?.userAborted;
      const hasText = streamed.trim().length > 0;
      if (!wasAborted && !failure && !hasText) {
        failure = "这一次没有等到回复，可以再试一次。";
      }
      const followUpsFromDone = Array.isArray(doneState.value?.follow_ups)
        ? doneState.value!.follow_ups!
            .filter((item): item is string => typeof item === "string" && !!item.trim())
            .slice(0, 4)
        : [];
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
          followUps: failure || wasAborted ? [] : followUpsFromDone,
          live2d: doneState.value?.live2d ?? null,
        },
        true,
      );
      if (abortRef.current === controller) {
        abortRef.current = null;
        setBusy(false);
      }
      if (wasAborted) {
        if (activeSessionRef.current?.id === sessionId) {
          if (hasText) setStageLine(lastStageLine(activeSessionRef.current, ""));
          notify("已停下这一句，你可以接着说", "info");
        }
      } else if (failure) {
        notify(failure, "error");
      } else {
        setServerOnline(true);
        const cleanForBubble = plainText(streamed);
        const shortBubble = cleanForBubble.length > 130 ? `${cleanForBubble.slice(0, 130)}…` : cleanForBubble;
        if (shortBubble) setStageLine(shortBubble);
        setEmotion(finalEmotion);
        l2dRef.current?.applyEmotion(finalEmotion, finalScore);
        if (preferencesRef.current.voice.autoSpeak && !preferencesRef.current.muted) {
          void speakMessage(streamed);
        }
      }
    },
    [
      busy,
      input,
      modelOverride,
      notify,
      patchAssistant,
      speakMessage,
      stopSpeech,
      useWeb,
    ],
  );

  const stopGeneration = useCallback(() => {
    abortRef.current?.abort();
    notify("正在停下…", "info");
  }, [notify]);

  const handleRetry = useCallback(
    (assistantMessage: Message) => {
      const current = activeSessionRef.current;
      if (!current || busy) return;
      const index = current.messages.findIndex((message) => message.id === assistantMessage.id);
      for (let i = index - 1; i >= 0; i -= 1) {
        if (current.messages[i].role === "user") {
          void sendMessage(current.messages[i].content, {
            reuseUserId: current.messages[i].id,
            replaceAssistantId: assistantMessage.id,
          });
          return;
        }
      }
      notify("没有找到要重试的那句话", "info");
    },
    [busy, sendMessage, notify],
  );

  const clearCurrentMemory = useCallback(async () => {
    setConfirmDialog(null);
    if (busy) {
      abortRef.current?.abort();
      abortRef.current = null;
      setBusy(false);
    }
    stopSpeech();
    const sessionId = activeSessionRef.current?.id;
    if (!sessionId) return;
    try {
      await clearServerMemory(sessionId);
      const fresh = sessionWithGreeting(
        { ...makeSession(), id: sessionId },
        greetingFor(cardRef.current),
      );
      setSessions((list) => list.map((session) => (session.id === sessionId ? fresh : session)));
      setStageLine(greetingFor(cardRef.current));
      setEmotion("neutral");
      setInput("");
      notify("这段对话与角色对它的记忆已清空，新的夜谈重新开始", "success");
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "清空对话记忆失败", "error");
    }
  }, [busy, notify, stopSpeech]);

  const requestClearMemory = useCallback(() => {
    if (!activeSessionRef.current) return;
    setConfirmDialog({
      title: "清空这段夜谈？",
      message: "当前屏幕上的对话，以及角色对这段会话的记忆，会一起被清空。这个动作无法撤回，其他历史对话不受影响。",
      label: "清空并重新开始",
      tone: "danger",
      action: clearCurrentMemory,
    });
  }, [clearCurrentMemory]);

  // ── Export & local data ────────────────────────────────────

  const handleExport = useCallback(() => {
    const current = activeSessionRef.current;
    if (!current) return;
    if (!current.messages.length || current.messages.every((message) => !message.content)) {
      notify("这段对话还没有可导出的内容", "info");
      return;
    }
    const markdown = sessionToMarkdown(current, cardRef.current?.name ?? "角色");
    downloadBlob(markdown, `${safeFilename(current.title)}.md`, "text/markdown;charset=utf-8");
    notify("已导出这段夜谈（Markdown）", "success");
  }, [notify]);

  const handleExportAll = useCallback(() => {
    const payload = {
      exportedAt: new Date().toISOString(),
      app: "Lunaria · 夜航手记",
      character: cardRef.current?.name ?? null,
      sessions,
    };
    downloadBlob(JSON.stringify(payload, null, 2), `lunaria-all-conversations-${Date.now()}.json`, "application/json");
    notify("已导出全部夜谈记录", "success");
  }, [notify, sessions]);

  const handleClearLocalData = useCallback(() => {
    if (busy) {
      abortRef.current?.abort();
      abortRef.current = null;
      setBusy(false);
    }
    stopSpeech();
    const resetPrefs = structuredClone(DEFAULT_PREFERENCES);
    setPreferences(resetPrefs);
    savePreferences(resetPrefs);
    setModelOverride(null);
    modelSecretRef.current = "";
    saveModelState(null);
    saveModelSecret("");
    setUseWeb(resetPrefs.defaultWeb);
    setLook(DEFAULT_LOOK);
    saveLook(DEFAULT_LOOK);
    const fresh = sessionWithGreeting(makeSession(), greetingFor(cardRef.current));
    setSessions([fresh]);
    setActiveSessionId(fresh.id);
    setStageLine(greetingFor(cardRef.current));
    setEmotion("neutral");
    setInput("");
  }, [busy, stopSpeech]);

  // ── Model override ─────────────────────────────────────────

  const handleApplyOverride = useCallback((override: LLMOverride | null, secret: string) => {
    modelSecretRef.current = secret;
    if (override) {
      setModelOverride(override);
      saveModelState({
        enabled: true,
        provider: (override.provider ?? "openai") as "mock" | "openai" | "deepseek" | "ollama",
        model: override.model ?? "",
        base_url: override.base_url ?? "",
      });
      saveModelSecret(secret);
    } else {
      setModelOverride(null);
      saveModelState(null);
      saveModelSecret("");
    }
  }, []);

  // ── Microphone / STT ───────────────────────────────────────

  const finishRecording = useCallback(async () => {
    const recorder = recorderRef.current;
    if (!recorder) return;
    const chunks = recordedChunksRef.current;
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
    recorderRef.current = null;
    recordStreamRef.current?.getTracks().forEach((track) => track.stop());
    recordStreamRef.current = null;
    setRecording(false);
    if (blob.size < 100) {
      notify("没有录到清晰的声音，再靠近麦克风试一次", "info");
      return;
    }
    setTranscribing(true);
    try {
      const result = await transcribeAudio(blob);
      const text = result.text?.trim();
      if (!text) {
        notify("没有听清这句话，可以再说一次", "info");
      } else {
        setInput((current) => {
          const next = current ? `${current}${/[，。！？,.!?]$/.test(current) ? "" : " "}${text}` : text;
          return next.slice(0, 4000);
        });
        notify("已经听写好了，看看文字再送出吧", "success");
        window.setTimeout(() => document.getElementById("chat-input")?.focus(), 50);
      }
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "语音识别没有成功", "error");
    } finally {
      setTranscribing(false);
    }
  }, [notify]);

  const toggleRecording = useCallback(async () => {
    if (transcribing) return;
    if (recording && recorderRef.current) {
      if (recorderRef.current.state !== "inactive") recorderRef.current.stop();
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      notify("这个浏览器不支持录音，请使用新版 Edge 或 Chrome", "error");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const preferred = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
      const mimeType = preferred.find((type) => MediaRecorder.isTypeSupported?.(type));
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      recordedChunksRef.current = [];
      recordStreamRef.current = stream;
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) recordedChunksRef.current.push(event.data);
      };
      recorder.onstop = () => {
        void finishRecording();
      };
      recorder.onerror = () => {
        setRecording(false);
        recordStreamRef.current?.getTracks().forEach((track) => track.stop());
        recordStreamRef.current = null;
        recorderRef.current = null;
        notify("录音中断了，请再试一次", "error");
      };
      recorderRef.current = recorder;
      stopSpeech();
      recorder.start();
      setRecording(true);
      notify("正在听你说。说完后再点一次，文字会落进输入框。", "info");
    } catch (reason) {
      const name = (reason as { name?: string })?.name;
      notify(
        name === "NotAllowedError"
          ? "浏览器没有麦克风权限，请在地址栏旁允许后重试"
          : "没有找到可用的麦克风，请检查设备连接",
        "error",
      );
    }
  }, [finishRecording, notify, recording, stopSpeech, transcribing]);

  // ── Drawers / immersive / shortcuts ────────────────────────

  const openDrawer = useCallback(
    (name: Exclude<DrawerName, null>) => {
      setMobileNavOpen(false);
      setDrawer((current) => (current === name ? null : name));
      if (name === "model" && !llmConfig && !llmConfigLoading) void refreshLlmConfig();
      if (name === "voice") void refreshVoiceCaps();
    },
    [llmConfig, llmConfigLoading, refreshLlmConfig, refreshVoiceCaps],
  );

  const closeDrawer = useCallback(() => setDrawer(null), []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (!drawer && !confirmDialog) handleNewSession();
        return;
      }
      if (event.key === "Escape" && !drawer && !confirmDialog && immersive) {
        setImmersive(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmDialog, drawer, handleNewSession, immersive]);

  const handleInteract = useCallback(
    (stage: InteractPayload) => {
      const text = stage.text?.trim() || "……嗯。";
      setStageLine(text);
      // Interaction is a gesture first. Only speak automatically when the
      // visitor has opted into voice; explicit speak buttons always work.
      if (preferencesRef.current.voice.autoSpeak && !preferencesRef.current.muted) {
        void speakMessage(stage.tts || stage.text || text);
      }
    },
    [speakMessage],
  );

  /** 换造型：只改舞台（立刻加载新模型），不动对话与角色；持久化由 useEffect(look) 落盘。 */
  const handleApplyLook = useCallback((next: StageLook) => {
    setCapabilities(null);
    setLook(next);
  }, []);

  const handleReady = useCallback((ready: boolean) => {
    if (!ready) return;
    // A freshly loaded model should already reflect the last emotion.
    const latest = [...(activeSessionRef.current?.messages ?? [])]
      .reverse()
      .find((message) => message.role === "assistant" && message.emotion);
    if (latest?.emotion) l2dRef.current?.applyEmotion(latest.emotion, latest.emotionScore ?? 1);
  }, []);

  const confirmAction = async () => {
    const dialog = confirmDialog;
    if (!dialog) return;
    setConfirmDialog(null);
    await dialog.action();
  };

  if (bootLoading) {
    return (
      <div className="boot-screen">
        <div className="boot-stars" aria-hidden="true" />
        <div className="boot-sigil">
          <span className="boot-orbit" />
          <MoonStar size={42} strokeWidth={1.15} />
        </div>
        <div className="boot-brand">Lunaria</div>
        <div className="boot-eyebrow">SALON DE NUIT · 夜航手记</div>
        <div className="boot-loading-line">
          <LoaderCircle size={14} className="spin" /> 正在点亮沙龙的灯…
        </div>
      </div>
    );
  }

  const activeSummary = characters.find((character) => character.id === activeCharacterId) ?? null;

  return (
    <div
      className={`app-shell ${immersive ? "is-immersive" : ""} ${preferences.reduceMotion ? "reduce-motion" : ""} ${preferences.ambient ? "ambient-on" : "ambient-off"}`}
    >
      <div className="app-atmosphere" aria-hidden="true">
        <span className="atmo-orb atmo-one" />
        <span className="atmo-orb atmo-two" />
        <span className="atmo-grain" />
      </div>

      {mobileNavOpen && (
        <button
          type="button"
          className="mobile-sidebar-backdrop"
          aria-label="关闭导航"
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      <Sidebar
        sessions={sessions}
        currentId={activeSessionId}
        onSelectSession={(id) => void handleSelectSession(id)}
        onNewSession={handleNewSession}
        onDeleteSession={handleDeleteSession}
        onOpenDrawer={openDrawer}
        activeDrawer={drawer}
        character={activeSummary}
        serverOnline={serverOnline}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      <Stage
        l2dRef={l2dRef}
        character={activeSummary}
        bubbleText={stageLine}
        emotion={emotion}
        speaking={speaking}
        muted={preferences.muted}
        ambient={preferences.ambient}
        immersive={immersive}
        onToggleMute={() => {
          const next = { ...preferencesRef.current, muted: !preferencesRef.current.muted };
          setPreferences(next);
          if (next.muted) stopSpeech();
        }}
        onToggleAmbient={() => setPreferences({ ...preferencesRef.current, ambient: !preferencesRef.current.ambient })}
        onToggleImmersive={() => {
          setMobileNavOpen(false);
          setImmersive((value) => !value);
        }}
        onOpenCharacters={() => setDrawer("characters")}
        onSpeak={(text) => void speakMessage(text)}
        onInteract={handleInteract}
        onReadyChange={handleReady}
        look={look}
        capabilities={capabilities}
        onCapabilitiesChange={setCapabilities}
        onOpenLooks={() => setDrawer("looks")}
      />

      <ChatPanel
        messages={messages}
        sessionId={activeSessionId}
        character={activeSummary}
        isStreaming={busy}
        followUps={followUps}
        input={input}
        useWeb={useWeb}
        recording={recording}
        transcribing={transcribing}
        serverOnline={serverOnline}
        onInputChange={setInput}
        onSend={(text) => void sendMessage(text)}
        onStop={stopGeneration}
        onRetry={handleRetry}
        onUseWebChange={setUseWeb}
        onMic={() => void toggleRecording()}
        onExport={handleExport}
        onClearMemory={requestClearMemory}
        onOpenMobileNav={() => setMobileNavOpen(true)}
        onOpenCharacters={() => setDrawer("characters")}
        onSpeak={(text) => void speakMessage(text)}
        onNotify={notify}
      />

      {drawer && (
        <ErrorBoundary
          resetKey={`${drawer}#${drawerRetry}`}
          fallback={() => (
            <DrawerCrashScreen
              onRetry={() => setDrawerRetry((value) => value + 1)}
              onClose={() => setDrawer(null)}
            />
          )}
        >
          <Suspense
            fallback={
              <div className="drawer-backdrop" role="presentation">
                <div className="drawer-boot" role="status" aria-live="polite">
                  <LoaderCircle size={16} className="spin" /> 正在展开工坊…
                </div>
              </div>
            }
          >
            {drawer === "characters" && (
              <CharacterDrawer
                characters={characters}
                activeId={activeCharacterId}
                onChanged={handleCharacterChanged}
                onNotify={notify}
                onClose={closeDrawer}
              />
            )}
            {drawer === "knowledge" && (
              <KnowledgeDrawer
                characterId={activeCharacterId}
                characterName={card?.name ?? activeSummary?.name ?? "角色"}
                onNotify={notify}
                onClose={closeDrawer}
              />
            )}
            {drawer === "model" && (
              <ModelDrawer
                config={llmConfig}
                configLoading={llmConfigLoading}
                override={modelOverride}
                onApplyOverride={handleApplyOverride}
                onConfigRefresh={async () => {
                  const config = await fetchLlmConfig();
                  setLlmConfig(config);
                }}
                onNotify={notify}
                onClose={closeDrawer}
              />
            )}
            {drawer === "voice" && (
              <VoiceDrawer
                preferences={preferences}
                onPreferencesChange={setPreferences}
                characterId={activeCharacterId}
                onNotify={notify}
                onCapabilitiesChange={handleVoiceCapabilities}
                onClose={closeDrawer}
              />
            )}
            {drawer === "settings" && (
              <SettingsDrawer
                preferences={preferences}
                onPreferencesChange={setPreferences}
                serverOnline={serverOnline}
                onExportAll={handleExportAll}
                onClearLocalData={handleClearLocalData}
                onNotify={notify}
                onClose={closeDrawer}
              />
            )}
            {drawer === "looks" && (
              <LooksDrawer look={look} onApply={handleApplyLook} onClose={closeDrawer} />
            )}
          </Suspense>
        </ErrorBoundary>
      )}

      {confirmDialog && (
        <ConfirmDialog
          title={confirmDialog.title}
          message={confirmDialog.message}
          label={confirmDialog.label}
          tone={confirmDialog.tone}
          onCancel={() => setConfirmDialog(null)}
          onConfirm={() => void confirmAction()}
        />
      )}

      {bootError && !serverOnline && (
        <div className="boot-error-chip" role="status">
          <AlertTriangle size={14} /> 角色服务暂时离线，聊天与档案可能在恢复连接后可用。
        </div>
      )}
      {speaking && (
        <div className="speaking-pill" aria-live="polite">
          <span className="speaking-bars" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          正在朗读
          <button type="button" onClick={stopSpeech} aria-label="停止朗读">
            <X size={13} />
          </button>
        </div>
      )}

      <ToastHost toasts={toasts} onDismiss={dismissToast} />
      <SceneCursor enabled={!preferences.reduceMotion} />
    </div>
  );
}
