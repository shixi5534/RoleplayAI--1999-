import { useEffect, useRef, useState } from "react";
import type { ChatMode, DanmakuItem } from "../lib/window-model";

interface Props {
  items: DanmakuItem[];
  focusedKey: string | null;
  onFocus: (key: string | null) => void;
}

/** 弹幕的行间错位（px）：四条轨道循环，营造「一行行飘过」的呼吸。 */
const LANES = [0, 34, 12, 52];

/**
 * 弹幕形态：一条消息按句切成弹，一行一句，不做气泡、不做边框。
 * 新的在下面、旧的在上；点一弹把它放大，其余退成浅灰。
 */
export function DanmakuLayer({ items, focusedKey, onFocus }: Props) {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const lastCount = useRef(0);

  useEffect(() => {
    const node = scrollerRef.current;
    if (!node) return;
    if (items.length !== lastCount.current) {
      lastCount.current = items.length;
      node.scrollTop = node.scrollHeight;
    }
  }, [items.length]);

  return (
    <div className="dm" ref={scrollerRef} role="log" aria-live="polite" aria-label="弹幕">
      {items.length === 0 && <p className="dm-empty">说一句话，回音会从这面墙上经过。</p>}
      {items.map((item, index) => {
        const mine = item.role === "user";
        const focused = focusedKey === item.key;
        const dim = focusedKey !== null && !focused;
        return (
          <button
            type="button"
            key={item.key}
            className={`dm-line ${mine ? "is-mine" : "is-her"} ${focused ? "is-focus" : ""} ${dim ? "is-dim" : ""} ${item.live ? "is-live" : ""}`}
            style={{ ["--lane" as string]: `${LANES[index % LANES.length]}px` }}
            onClick={() => onFocus(focused ? null : item.key)}
            aria-pressed={focused}
          >
            {mine && <span className="dm-who">你</span>}
            <span className="dm-text">{item.text}</span>
            {item.live && <i className="dm-caret" aria-hidden="true" />}
          </button>
        );
      })}
    </div>
  );
}
