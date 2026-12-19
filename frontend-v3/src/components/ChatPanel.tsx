import { memo, useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowUp,
  ArrowUpRight,
  AudioLines,
  Check,
  CloudRain,
  Coffee,
  Copy,
  Download,
  Eraser,
  Globe2,
  Menu,
  Mic,
  MoonStar,
  RefreshCw,
  Sparkles,
  Square,
  Volume2,
  WandSparkles,
} from "lucide-react";
import type { CharacterCard, CharacterSummary, Message } from "../types";
import { clockTime, emotionLabel } from "../lib/utils";
import { Markdown } from "./Markdown";

interface Props {
  messages: Message[];
  /** Active conversation id — used to reset the scroll position per session. */
  sessionId: string;
  character: CharacterSummary | null;
  card: CharacterCard | null;
  isStreaming: boolean;
  followUps: string[];
  input: string;
  useWeb: boolean;
  recording: boolean;
  transcribing: boolean;
  serverOnline: boolean;
  onInputChange: (value: string) => void;
  onSend: (text?: string) => void;
  onStop: () => void;
  onRetry: (message: Message) => void;
  onUseWebChange: (value: boolean) => void;
  onMic: () => void;
  onExport: () => void;
  onClearMemory: () => void;
  onOpenMobileNav: () => void;
  onOpenCharacters: () => void;
  onSpeak: (text: string, message?: Message) => void;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
}

const SUGGESTIONS = [
  {
    icon: Coffee,
    title: "今天有点累，陪我说说话吧。",
    sub: "不必解决问题，只想有人在听",
    tone: "violet",
  },
  {
    icon: CloudRain,
    title: "你还记得那些雨天吗？",
    sub: "从一段你真正记得的往事说起",
    tone: "blue",
  },
  {
    icon: Sparkles,
    title: "如果用一个词形容此刻的你？",
    sub: "让她说说自己，也许会更了解她",
    tone: "gold",
  },
];

const EMOTION_LABEL_OVERRIDE: Record<string, string> = {
  happy: "愉悦",
  sad: "难过",
  angry: "生气",
  anxious: "不安",
  surprise: "讶异",
  fear: "不安",
  neutral: "平静",
  love: "心动",
  grateful: "感激",
  excited: "雀跃",
  disappointed: "失落",
  lonely: "孤单",
  embarrassed: "局促",
  confused: "困惑",
  sleepy: "困倦",
};

function heroName(character: CharacterSummary | null): string {
  return character?.name.split(/[（(]/)[0]?.trim() || "无名者";
}

const MessageRecord = memo(function MessageRecord({
  message,
  characterName,
  isLast,
  isStreaming,
  onRetry,
  onSpeak,
  onNotify,
}: {
  message: Message;
  characterName: string;
  isLast: boolean;
  isStreaming: boolean;
  onRetry: (message: Message) => void;
  onSpeak: (text: string, message?: Message) => void;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
}) {
  const [copied, setCopied] = useState(false);
  const pending = !!message.pending;
  const isAssistant = message.role === "assistant";

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
      onNotify("已复制这段话", "success");
    } catch {
      onNotify("浏览器没有允许访问剪贴板", "error");
    }
  };

  if (message.role === "user") {
    return (
      <article className="message message-user" data-message-id={message.id}>
        <div className="user-bubble">
          <p>{message.content}</p>
          <time>{clockTime(message.createdAt)}</time>
        </div>
      </article>
    );
  }

  return (
    <article
      className={`message message-assistant ${message.greeting ? "is-greeting" : ""} ${pending ? "is-pending" : ""} ${message.error ? "has-error" : ""}`}
      data-message-id={message.id}
    >
      <div className="assistant-avatar" aria-hidden="true">
        <MoonStar size={15} strokeWidth={1.7} />
      </div>
      <div className="assistant-main">
        <div className="assistant-meta">
          <span className="assistant-name">{characterName}</span>
          {message.emotion && !pending && !message.greeting && (
            <span className={`emotion-tag emotion-${message.emotion}`}>
              {EMOTION_LABEL_OVERRIDE[message.emotion] ?? emotionLabel(message.emotion)}
            </span>
          )}
          <time>{clockTime(message.createdAt)}</time>
        </div>

        <div className="assistant-prose">
          {pending && !message.content && (
            <span className="thinking-dots" aria-label="正在酝酿回复">
              <i />
              <i />
              <i />
            </span>
          )}
          {message.content && <Markdown>{message.content}</Markdown>}
          {pending && message.content && <span className="stream-caret" aria-hidden="true" />}
        </div>

        {message.stopped && (
          <div className="message-note">
            <Square size={11} /> 回答停在你的手势里，已保留这段文字
          </div>
        )}

        {message.error && (
          <div className="message-error" role="alert">
            <AlertCircle size={16} />
            <div>
              <b>这一句没能送达</b>
              <p>{message.error}</p>
            </div>
            <button type="button" onClick={() => onRetry(message)}>
              <RefreshCw size={13} /> 再试一次
            </button>
          </div>
        )}

        {!pending && message.content && (
          <div className={`message-actions ${isLast ? "is-visible" : ""}`}>
            <button type="button" onClick={copy} title="复制这段话" aria-label="复制这段话">
              {copied ? <Check size={14} /> : <Copy size={14} />}
              <span>{copied ? "已复制" : "复制"}</span>
            </button>
            <button
              type="button"
              onClick={() => onSpeak(message.content, message)}
              title="朗读这段话"
              aria-label="朗读这段话"
              disabled={isStreaming && pending}
            >
              <Volume2 size={14} />
              <span>朗读</span>
            </button>
          </div>
        )}
      </div>
    </article>
  );
});

export function ChatPanel({
  messages,
  sessionId,
  character,
  card,
  isStreaming,
  followUps,
  input,
  useWeb,
  recording,
  transcribing,
  serverOnline,
  onInputChange,
  onSend,
  onStop,
  onRetry,
  onUseWebChange,
  onMic,
  onExport,
  onClearMemory,
  onOpenMobileNav,
  onOpenCharacters,
  onSpeak,
  onNotify,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // Keep the latest callbacks in a ref and hand memoised children stable
  // identities, so a finished message does not re-render for every streamed
  // token (or for each keystroke in the composer).
  const handlersRef = useRef({ onRetry, onSpeak, onNotify });
  handlersRef.current = { onRetry, onSpeak, onNotify };
  const stableRetry = useCallback((message: Message) => handlersRef.current.onRetry(message), []);
  const stableSpeak = useCallback(
    (text: string, message?: Message) => handlersRef.current.onSpeak(text, message),
    [],
  );
  const stableNotify = useCallback(
    (message: string, tone?: "info" | "success" | "error") => handlersRef.current.onNotify(message, tone),
    [],
  );
  const name = heroName(character);
  const hasUserMessage = messages.some((message) => message.role === "user");
  const lastAssistantId = [...messages].reverse().find((m) => m.role === "assistant")?.id;
  const isEmpty = messages.length === 0;
  const maxLength = 4000;

  useEffect(() => {
    stickToBottomRef.current = true;
    const node = scrollRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [character?.id, sessionId]);

  useEffect(() => {
    if (!stickToBottomRef.current) return;
    const node = scrollRef.current;
    if (!node) return;
    const frame = requestAnimationFrame(() => {
      node.scrollTop = node.scrollHeight;
    });
    return () => cancelAnimationFrame(frame);
  }, [messages, isStreaming, followUps.length]);

  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 126)}px`;
  }, [input]);

  const handleScroll = () => {
    const node = scrollRef.current;
    if (!node) return;
    stickToBottomRef.current = node.scrollHeight - node.scrollTop - node.clientHeight < 96;
  };

  const submit = () => {
    if (isStreaming || !input.trim()) return;
    onSend();
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <section className="chat-panel" aria-label="与角色对话">
      <header className="chat-header">
        <button
          type="button"
          className="icon-btn mobile-nav-trigger"
          onClick={onOpenMobileNav}
          aria-label="打开导航"
        >
          <Menu size={20} />
        </button>
        <button type="button" className="chat-avatar" onClick={onOpenCharacters} aria-label="查看角色档案">
          <span>{name.slice(0, 1)}</span>
          <i className={serverOnline ? "is-online" : ""} />
        </button>
        <div className="chat-heading">
          <div className="chat-heading-title">
            <h2>{name}</h2>
            <span className="chat-room-tag">SALON PRIVÉ</span>
          </div>
          <p>
            <i className={serverOnline ? "status-pip is-online" : "status-pip"} />
            {serverOnline ? "在此相伴 · 正在听你说" : "正在等待服务回应"}
          </p>
        </div>
        <div className="chat-header-actions">
          <button
            type="button"
            className="icon-btn"
            onClick={onExport}
            title="导出这段对话"
            aria-label="导出这段对话"
          >
            <Download size={17} />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={onClearMemory}
            title="清空这段对话与角色记忆"
            aria-label="清空这段对话与角色记忆"
          >
            <Eraser size={17} />
          </button>
        </div>
      </header>

      <div className="chat-garland" aria-hidden="true">
        <span />
        <i>
          <MoonStar size={11} /> a quiet hour, kept just for two
        </i>
        <span />
      </div>

      <div
        className="messages"
        ref={scrollRef}
        onScroll={handleScroll}
        role="log"
        aria-live="polite"
        aria-relevant="additions text"
        aria-busy={isStreaming}
        aria-label="对话记录"
      >
        {isEmpty && (
          <div className="chat-welcome">
            <div className="welcome-crest" aria-hidden="true">
              <span />
              <MoonStar size={28} strokeWidth={1.25} />
              <span />
            </div>
            <span className="eyebrow">A PRIVATE HOUR</span>
            <h2>
              月光落在桌沿，
              <br />
              今晚想从哪里说起？
            </h2>
            <p>
              {name}已经为你留了位置。不必想好开场白，
              <br className="desktop-only" />
              一句话，或一声叹息，都可以。
            </p>
          </div>
        )}

        <div className="message-stack">
          {messages.map((message, index) => (
            <MessageRecord
              key={message.id}
              message={message}
              characterName={name}
              isLast={message.id === lastAssistantId}
              isStreaming={isStreaming && !!message.pending}
              onRetry={stableRetry}
              onSpeak={stableSpeak}
              onNotify={stableNotify}
            />
          ))}
        </div>

        {!hasUserMessage && !isStreaming && (
          <div className="starter-block">
            <div className="starter-heading">
              <span>不妨从这里开始</span>
              <i />
              <small>OPENERS</small>
            </div>
            <div className="starter-list">
              {SUGGESTIONS.map(({ icon: Icon, title, sub, tone }) => (
                <button
                  key={title}
                  type="button"
                  className={`starter-card tone-${tone}`}
                  onClick={() => onSend(title)}
                >
                  <span className="starter-icon">
                    <Icon size={17} />
                  </span>
                  <span className="starter-copy">
                    <b>{title}</b>
                    <small>{sub}</small>
                  </span>
                  <ArrowUpRight size={16} className="starter-arrow" />
                </button>
              ))}
            </div>
          </div>
        )}

        {!isStreaming && followUps.length > 0 && hasUserMessage && (
          <div className="followups" aria-label="继续聊聊">
            <span className="followups-label">
              <WandSparkles size={13} /> 顺着话头
            </span>
            <div className="followup-list">
              {followUps.slice(0, 4).map((text) => (
                <button key={text} type="button" onClick={() => onSend(text)}>
                  {text}
                  <ArrowUpRight size={13} />
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      <footer className="composer-zone">
        <div className={`composer-card ${recording ? "is-recording" : ""} ${isStreaming ? "is-streaming" : ""}`}>
          <textarea
            id="chat-input"
            ref={textareaRef}
            rows={1}
            value={input}
            onChange={(event) => onInputChange(event.target.value.slice(0, maxLength))}
            onKeyDown={onKeyDown}
            placeholder={isStreaming ? `${name}正在斟酌措辞…` : `写给${name}，此刻想说的话…`}
            aria-label="输入消息"
            maxLength={maxLength}
            disabled={recording || transcribing}
            enterKeyHint="send"
          />
          <div className="composer-toolbar">
            <div className="composer-tools">
              <button
                type="button"
                className={`composer-chip ${useWeb ? "is-active" : ""}`}
                onClick={() => onUseWebChange(!useWeb)}
                aria-pressed={useWeb}
                title="开启后，本轮回复会先联网检索，再结合角色记忆回答"
              >
                <Globe2 size={15} />
                <span>联网</span>
                <i>{useWeb ? "ON" : "OFF"}</i>
              </button>
              <button
                type="button"
                className={`composer-chip mic-chip ${recording ? "is-recording" : ""}`}
                onClick={onMic}
                disabled={transcribing}
                aria-pressed={recording}
                title={recording ? "再点一次结束录音并转成文字" : "录下你的声音并转成文字"}
              >
                {recording ? <Square size={12} fill="currentColor" /> : <Mic size={15} />}
                <span>{transcribing ? "正在辨认…" : recording ? "结束录音" : "语音"}</span>
                {recording && <i className="recording-dot" />}
              </button>
              {useWeb && !isStreaming && (
                <span className="web-hint">
                  <Globe2 size={11} /> 本轮会先看看外面的世界
                </span>
              )}
            </div>
            <div className="composer-submit-wrap">
              {isStreaming ? (
                <button type="button" className="send-btn stop-btn" onClick={onStop} title="停止生成">
                  <Square size={13} fill="currentColor" />
                  <span>停下</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="send-btn"
                  onClick={submit}
                  disabled={!input.trim() || recording || transcribing}
                  aria-label="发送消息"
                  title="发送（Enter）"
                >
                  <span>送出</span>
                  <ArrowUp size={17} strokeWidth={2.1} />
                </button>
              )}
            </div>
          </div>
        </div>
        <div className="composer-footnote">
          <span>
            <i className="keycap">Enter</i> 送出
            <i className="keycap">Shift + Enter</i> 换行
          </span>
          <span className={input.length > 3600 ? "is-near-limit" : ""}>
            {input.length} / {maxLength}
          </span>
        </div>
      </footer>
    </section>
  );
}
