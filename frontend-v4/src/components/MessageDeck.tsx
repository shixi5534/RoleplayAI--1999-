import { useEffect, useMemo, useRef, useState } from "react";
import type { Message } from "../types";
import { emotionLabel, plainText, primaryName } from "../lib/utils";
import { Markdown } from "./Markdown";

interface Props {
  messages: Message[];
  mode: "list" | "typewriter";
  characterName: string;
}

function visible(messages: Message[]): Message[] {
  return messages.filter((m) => {
    if (m.error) return false;
    if (m.pending && !m.content.trim()) return true;
    return !!m.content.trim();
  });
}

/** 书页：左对齐的她的段落，右对齐的你的话，没有气泡框。 */
export function MessageDeck({ messages, mode, characterName }: Props) {
  const list = useMemo(() => visible(messages), [messages]);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const name = primaryName(characterName || "无名者");
  const lastLen = list[list.length - 1]?.content.length ?? 0;

  useEffect(() => {
    if (mode !== "list") return;
    const node = scrollerRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [mode, list.length, lastLen]);

  if (mode === "list") {
    return (
      <div className="deck deck-list" ref={scrollerRef} role="log" aria-live="polite" aria-label="消息">
        {list.length === 0 && <p className="dm-empty">还没有对话。</p>}
        {list.map((message) => {
          const mine = message.role === "user";
          return (
            <div key={message.id} className={`lp ${mine ? "is-mine" : "is-her"}`}>
              <span className="lp-who">{mine ? "你" : name}</span>
              <div className="lp-body">
                {message.content.trim() ? (
                  mine ? <p>{message.content}</p> : <Markdown>{message.content}</Markdown>
                ) : (
                  <span className="dm-caret" aria-label="正在输入" />
                )}
                {message.pending && message.content.trim() && <i className="dm-caret" aria-hidden="true" />}
              </div>
            </div>
          );
        })}
      </div>
    );
  }

  // 打字机：只留最新的一段，逐字落定
  const latest = [...list].reverse().find((m) => m.role === "assistant");
  return <Typewriter message={latest} name={name} />;
}

function Typewriter({ message, name }: { message?: Message; name: string }) {
  const full = message ? plainText(message.content) : "";
  const [shown, setShown] = useState(0);

  useEffect(() => setShown(0), [message?.id]);
  useEffect(() => {
    if (!full || shown >= full.length) return;
    const timer = window.setTimeout(() => setShown((v) => Math.min(full.length, v + 1)), 24);
    return () => window.clearTimeout(timer);
  }, [full, shown]);

  return (
    <div className="deck deck-type" role="log" aria-live="polite" aria-label="打字机">
      <span className="lp-who">{name}</span>
      <p className="type-text">
        {full.slice(0, shown)}
        <i className="dm-caret" aria-hidden="true" />
      </p>
    </div>
  );
}
