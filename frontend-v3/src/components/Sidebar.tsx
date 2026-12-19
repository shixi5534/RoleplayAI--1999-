import {
  AudioLines,
  BookOpenText,
  ChevronRight,
  Cpu,
  MessageSquareText,
  MoonStar,
  Plus,
  Settings2,
  Shirt,
  Sparkles,
  Trash2,
  UsersRound,
  X,
} from "lucide-react";
import type { CharacterSummary, DrawerName, Session } from "../types";
import { primaryName, relativeTime, secondaryName } from "../lib/utils";

interface Props {
  sessions: Session[];
  currentId: string;
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  onDeleteSession: (id: string) => void;
  onOpenDrawer: (name: Exclude<DrawerName, null>) => void;
  activeDrawer: DrawerName;
  character: CharacterSummary | null;
  serverOnline: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

const NAV: Array<{
  name: Exclude<DrawerName, null>;
  label: string;
  icon: typeof UsersRound;
}> = [
  { name: "characters", label: "角色档案", icon: UsersRound },
  { name: "looks", label: "造型衣橱", icon: Shirt },
  { name: "knowledge", label: "记忆与书库", icon: BookOpenText },
  { name: "model", label: "思考引擎", icon: Cpu },
  { name: "voice", label: "声音工坊", icon: AudioLines },
  { name: "settings", label: "偏好设置", icon: Settings2 },
];

export function Sidebar({
  sessions,
  currentId,
  onSelectSession,
  onNewSession,
  onDeleteSession,
  onOpenDrawer,
  activeDrawer,
  character,
  serverOnline,
  mobileOpen,
  onCloseMobile,
}: Props) {
  const ordered = [...sessions].sort((a, b) => b.updatedAt - a.updatedAt);
  const name = character ? primaryName(character.name) : "等待角色";
  const sub = character ? secondaryName(character.name) || "Ms. Stranger" : "未连接";

  return (
    <aside className={`sidebar ${mobileOpen ? "is-open" : ""}`} aria-label="会话与功能导航">
      <div className="brand-row">
        <div className="brand-mark" aria-hidden="true">
          <MoonStar size={24} strokeWidth={1.6} />
          <i />
        </div>
        <div className="brand-copy">
          <div className="brand-name">Lunaria</div>
          <div className="brand-sub">夜航手记 · SALON DE NUIT</div>
        </div>
        <button type="button" className="icon-btn sidebar-close" onClick={onCloseMobile} aria-label="关闭导航">
          <X size={19} />
        </button>
      </div>

      <div className="sidebar-ornament" aria-hidden="true">
        <span />
        <i>MMXXVI</i>
        <span />
      </div>

      <button type="button" className="new-chat-btn" onClick={onNewSession}>
        <span className="new-chat-icon">
          <Plus size={18} />
        </span>
        <span>
          <b>开启新的夜谈</b>
          <small>NEW CONVERSATION</small>
        </span>
        <Sparkles size={15} className="new-chat-spark" />
      </button>

      <div className="section-heading">
        <span>夜谈记录</span>
        <span className="section-count">{ordered.length}</span>
      </div>

      <nav className="session-list" aria-label="历史对话">
        {ordered.length === 0 && (
          <div className="session-empty">
            <MessageSquareText size={21} />
            <p>还没有留下对话</p>
            <small>从第一句问候开始吧</small>
          </div>
        )}
        {ordered.map((session) => {
          const active = session.id === currentId;
          const last = [...session.messages].reverse().find((m) => m.content && !m.error);
          return (
            <div key={session.id} className={`session-item ${active ? "is-active" : ""}`}>
              <button
                type="button"
                className="session-main"
                onClick={() => {
                  onSelectSession(session.id);
                  onCloseMobile();
                }}
                aria-current={active ? "page" : undefined}
              >
                <span className="session-sigil" aria-hidden="true">
                  {active ? <MoonStar size={14} /> : <MessageSquareText size={14} />}
                </span>
                <span className="session-copy">
                  <b>{session.title}</b>
                  <small>{last?.content.replace(/\s+/g, " ").slice(0, 30) || "等待第一句话"} </small>
                </span>
                <time>{relativeTime(session.updatedAt)}</time>
              </button>
              <button
                type="button"
                className="session-delete"
                onClick={(event) => {
                  event.stopPropagation();
                  onDeleteSession(session.id);
                }}
                aria-label={`删除对话：${session.title}`}
                title="删除这条对话"
              >
                <Trash2 size={13} />
              </button>
            </div>
          );
        })}
      </nav>

      <div className="sidebar-spacer" />

      <nav className="nav-list" aria-label="功能工坊">
        {NAV.map(({ name: key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            className={`nav-item ${activeDrawer === key ? "is-active" : ""}`}
            onClick={() => onOpenDrawer(key)}
          >
            <span className="nav-icon">
              <Icon size={18} strokeWidth={1.7} />
            </span>
            <span>{label}</span>
            <ChevronRight size={14} className="nav-chevron" />
          </button>
        ))}
      </nav>

      <button type="button" className="companion-card" onClick={() => onOpenDrawer("characters")}>
        <span className="companion-avatar">
          <span>{name.slice(0, 1)}</span>
          <i className={serverOnline ? "is-online" : ""} />
        </span>
        <span className="companion-copy">
          <small>当前相伴 · ACTIVE</small>
          <b>{name}</b>
          <em>{sub}</em>
        </span>
        <ChevronRight size={15} />
      </button>
    </aside>
  );
}
