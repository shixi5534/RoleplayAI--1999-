/**
 * 浮窗手记 v4 · 纯数据与纯函数（Node 单测可直接跑）。
 */
import type { Message } from "../types";

export type ChatMode = "danmaku" | "list" | "typewriter";
export type DrawerTab = "rag" | "web" | "mode" | "feedback" | "probe";

export const CHAT_MODES: ReadonlyArray<{ id: ChatMode; label: string; hint: string }> = [
  { id: "danmaku", label: "弹幕", hint: "一句一弹，从下往上浮。" },
  { id: "list", label: "书页", hint: "完整对读，不丢上下文。" },
  { id: "typewriter", label: "打字机", hint: "只留最近一段，逐字落定。" },
];

export interface RailItem {
  key: string;
  title: string;
  tag: string;
  more: string;
  checked: boolean;
  disabled?: boolean;
  group: "rag" | "flag" | "mode";
}

/* ───────────── 弹幕：一句话是一弹 ───────────── */

export interface DanmakuItem {
  key: string;
  messageId: string;
  role: "user" | "assistant";
  text: string;
  index: number;
  live: boolean;
  createdAt: number;
}

const SEGMENT_LIMIT = 34;
const LIVE_MIN = 12;
const CLOSERS = /[」』”’）)\]】》]/;
const ENDS = /[。！？…；.!?;]/;

export function splitDanmaku(raw: string, streaming: boolean): string[] {
  const text = raw
    .replace(/```[\s\S]*?```/g, "（代码块）")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s{0,3}>\s?/gm, "")
    .replace(/^\s{0,3}[-+*]\s+/gm, "")
    .replace(/^\s{0,3}\d+[.)、]\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1$2")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/\r/g, "")
    .trim();
  if (!text) return [];

  const sentences: string[] = [];
  const push = (piece: string) => {
    let rest = piece.trim();
    while (rest.length > SEGMENT_LIMIT) {
      sentences.push(rest.slice(0, SEGMENT_LIMIT));
      rest = rest.slice(SEGMENT_LIMIT).trimStart();
    }
    if (rest) sentences.push(rest);
  };

  let buffer = "";
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (ch === "\n") {
      push(buffer);
      buffer = "";
      continue;
    }
    buffer += ch;
    if (!ENDS.test(ch)) continue;
    const isLatinEnd = /[.!?;]/.test(ch) && (i + 1 >= text.length || /\s/.test(text[i + 1]));
    if (/[.!?;]/.test(ch) && !isLatinEnd) continue;
    while (i + 1 < text.length && (CLOSERS.test(text[i + 1]) || (ENDS.test(text[i + 1]) && !/[.!?;]/.test(text[i + 1])))) {
      i += 1;
      buffer += text[i];
    }
    push(buffer);
    buffer = "";
  }
  const tail = buffer.trim();
  if (tail && (!streaming || tail.length >= LIVE_MIN)) push(tail);
  return sentences;
}

export function buildDanmaku(messages: ReadonlyArray<Message>): DanmakuItem[] {
  const items: DanmakuItem[] = [];
  for (const message of messages) {
    if (message.error) continue;
    if (!message.content.trim() && !message.pending) continue;
    const streaming = !!message.pending;
    const segments = splitDanmaku(message.content, streaming);
    segments.forEach((text, index) => {
      items.push({
        key: `${message.id}:${index}`,
        messageId: message.id,
        role: message.role,
        text,
        index,
        live: streaming && index === segments.length - 1,
        createdAt: message.createdAt,
      });
    });
  }
  return items;
}

/* ───────────── 抽屉：点放大、滚轮上下切换 ───────────── */

export function wheelStepper(current: number, count: number, deltaY: number, threshold = 48, maxStep = 3): { index: number; moved: number } {
  if (count <= 0) return { index: 0, moved: 0 };
  const safeCurrent = Math.min(count - 1, Math.max(0, current));
  const direction = deltaY > 0 ? 1 : deltaY < 0 ? -1 : 0;
  if (!direction || Math.abs(deltaY) < threshold) return { index: safeCurrent, moved: 0 };
  const step = Math.min(maxStep, Math.max(1, Math.floor(Math.abs(deltaY) / threshold)));
  const next = Math.min(count - 1, Math.max(0, safeCurrent + direction * step));
  return { index: next, moved: next - safeCurrent };
}

export function focusIndex(current: number | null, clicked: number): number | null {
  return current === clicked ? null : clicked;
}

export function itemScale(index: number, focused: number | null): number {
  if (focused === null) return 1;
  return focused === index ? 1 : 0.9;
}
