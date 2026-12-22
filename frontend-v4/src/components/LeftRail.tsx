import { useRef, useState } from "react";
import { ChevronLeft, Menu } from "lucide-react";
import type { KnowledgeChannel, Preferences } from "../types";
import { CHAT_MODES, focusIndex, itemScale, wheelStepper, type ChatMode, type DrawerTab, type RailItem } from "../lib/window-model";
import { FeedbackForm, ProbeList } from "./StatusPanel";

interface Props {
  tab: DrawerTab;
  onTab: (tab: DrawerTab) => void;
  channels: KnowledgeChannel[];
  onToggleChannel: (name: string, enabled: boolean) => void;
  useWeb: boolean;
  onUseWebChange: (value: boolean) => void;
  mode: ChatMode;
  onModeChange: (mode: ChatMode) => void;
  preferences: Preferences;
  onPreferencesChange: (patch: Partial<Preferences>) => void;
  /** 点击凸出的小标签时切换「钉住」；移开鼠标自动收回。 */
  pinned: boolean;
  onTogglePin: () => void;
  onHoverChange: (hover: boolean) => void;
  /** 控制 CSS 的滑入滑出：悬停或钉住时打开。 */
  className?: string;
}

/**
 * 左侧抽屉：平时整块收在画面外，只露出一枚凸出的小标签（握把）。
 * 鼠标移到标签上（或点击钉住）时整块玻璃从左边滑出来 —— 记忆 / 网络 / 模式 / 回馈 / 测试。
 */
export function LeftRail(props: Props) {
  const { tab, onTab, channels, mode, useWeb } = props;
  const [focus, setFocus] = useState<number | null>(null);
  const acc = useRef(0);
  const listRef = useRef<HTMLDivElement>(null);

  const items: RailItem[] = (() => {
    if (tab === "rag") {
      return channels.map((c) => ({
        key: c.name,
        title: c.label,
        tag: c.kind_label,
        more: c.note || (c.enabled ? "已接入本轮检索。" : "未启用。"),
        checked: c.enabled,
        disabled: !c.available,
        group: "rag",
      }));
    }
    if (tab === "web") {
      return [
        { key: "web-now", title: "本轮联网", tag: useWeb ? "开" : "关", more: "只影响这一轮：下一次发消息即刻生效。", checked: useWeb, group: "flag" },
        { key: "web-default", title: "新对话默认联网", tag: props.preferences.defaultWeb ? "开" : "关", more: "记在本机偏好里。", checked: props.preferences.defaultWeb, group: "flag" },
      ];
    }
    if (tab === "mode") {
      return CHAT_MODES.map((m) => ({
        key: m.id,
        title: m.label,
        tag: mode === m.id ? "当前" : "",
        more: m.hint,
        checked: mode === m.id,
        group: "mode",
      }));
    }
    return [];
  })();

  const activate = (item: RailItem) => {
    if (item.group === "rag") {
      const channel = channels.find((c) => c.name === item.key);
      if (channel?.available) props.onToggleChannel(channel.name, !channel.enabled);
    } else if (item.group === "flag") {
      if (item.key === "web-now") props.onUseWebChange(!useWeb);
      else props.onPreferencesChange({ defaultWeb: !props.preferences.defaultWeb });
    } else if (item.group === "mode") {
      props.onModeChange(item.key as ChatMode);
    }
  };

  // 滚轮：原生非 passive 监听，在列表上滚动只切换放大的条目
  const bindWheel = (node: HTMLDivElement | null) => {
    if (!node || items.length === 0) return;
    node.onwheel = (event: WheelEvent) => {
      event.preventDefault();
      const current = focus ?? 0;
      acc.current += event.deltaY;
      const threshold = focus === null ? 24 : 44;
      const { index, moved } = wheelStepper(current, items.length, acc.current, threshold, 2);
      if (moved !== 0) {
        acc.current = 0;
        setFocus(index);
      }
    };
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (items.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const current = focus ?? 0;
      setFocus(Math.min(items.length - 1, Math.max(0, current + (event.key === "ArrowDown" ? 1 : -1))));
    } else if (event.key === "Enter" && focus !== null && items[focus]) {
      event.preventDefault();
      activate(items[focus]);
    } else if (event.key === "Escape") {
      setFocus(null);
    }
  };

  const main = tab === "feedback" || tab === "probe";

  return (
    <div
      className={`dock dock-left ${props.className ?? ""}`}
      onMouseEnter={() => props.onHoverChange(true)}
      onMouseLeave={() => props.onHoverChange(false)}
    >
      <button
        type="button"
        className="dock-grip"
        onClick={props.onTogglePin}
        aria-expanded={props.pinned}
        aria-label={props.pinned ? "收起左侧栏" : "展开左侧栏"}
        title="记忆 · 网络 · 模式（悬停或点击展开）"
      >
        {props.pinned ? <ChevronLeft size={16} /> : <Menu size={16} />}
        <span>记</span>
      </button>

      <aside className="dock-panel side glass" aria-label="侧栏" aria-hidden={!props.className?.includes("is-open")}>
        <nav className="side-tabs" role="tablist" aria-label="侧栏页签">
          {[
            { id: "rag", label: "记忆" },
            { id: "web", label: "网络" },
            { id: "mode", label: "模式" },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className={tab === t.id ? "is-active" : ""}
              onClick={() => {
                setFocus(null);
                onTab(t.id as DrawerTab);
              }}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <div className="side-body">
          {!main && (
            <div
              className="side-list"
              ref={bindWheel}
              role="listbox"
              tabIndex={0}
              aria-label="条目"
              aria-activedescendant={focus !== null ? `side-item-${focus}` : undefined}
              onKeyDown={onKeyDown}
            >
              {items.length === 0 && <p className="side-empty">正在读取…</p>}
              {items.map((item, index) => {
                const focused = focus === index;
                const dim = focus !== null && !focused;
                return (
                  <div
                    key={item.key}
                    id={`side-item-${index}`}
                    role="option"
                    aria-selected={focused}
                    className={`side-item ${focused ? "is-focus" : ""} ${dim ? "is-dim" : ""} ${item.checked ? "is-on" : ""} ${item.disabled ? "is-off" : ""}`}
                    style={{ ["--sc" as string]: itemScale(index, focus) }}
                    onClick={() => setFocus(focusIndex(focus, index))}
                    onDoubleClick={() => activate(item)}
                  >
                    <div className="side-item-row">
                      <b>{item.title}</b>
                      {item.tag && <span>{item.tag}</span>}
                      <button
                        type="button"
                        className={`side-dot ${item.checked ? "is-on" : ""}`}
                        aria-label={item.checked ? "关闭" : "启用"}
                        aria-pressed={item.checked}
                        disabled={item.disabled}
                        onClick={(event) => {
                          event.stopPropagation();
                          activate(item);
                        }}
                      />
                    </div>
                    <p className="side-item-more">{item.more}</p>
                  </div>
                );
              })}
              {tab === "mode" && (
                <label className="side-check">
                  <input
                    type="checkbox"
                    checked={props.preferences.reduceMotion}
                    onChange={(e) => props.onPreferencesChange({ reduceMotion: e.target.checked })}
                  />
                  减少动态
                </label>
              )}
            </div>
          )}
          {tab === "feedback" && <FeedbackForm />}
          {tab === "probe" && <ProbeList autoRun />}
        </div>

        <div className="side-foot" role="tablist" aria-label="回馈与测试">
          <button type="button" role="tab" aria-selected={tab === "feedback"} className={tab === "feedback" ? "is-active" : ""} onClick={() => onTab(tab === "feedback" ? "rag" : "feedback")}>
            回馈
          </button>
          <button type="button" role="tab" aria-selected={tab === "probe"} className={tab === "probe" ? "is-active" : ""} onClick={() => onTab(tab === "probe" ? "rag" : "probe")}>
            测试
          </button>
        </div>
      </aside>
    </div>
  );
}
