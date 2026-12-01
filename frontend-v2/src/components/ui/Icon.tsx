export type IconName = "chat" | "character" | "history" | "voice" | "settings" | "send" | "stop" | "mic" | "web" | "book" | "close" | "sun" | "moon" | "play" | "trash" | "chevron";

const PATHS: Record<IconName, React.ReactNode> = {
  chat: <><path d="M4 5h16v11H9l-5 4V5Z"/><path d="M8 9h8M8 12h5"/></>,
  character: <><circle cx="12" cy="8" r="4"/><path d="M4 21c0-5 3-8 8-8s8 3 8 8"/></>,
  history: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  voice: <><path d="M4 10v4h4l5 4V6l-5 4H4Z"/><path d="M16 9c2 2 2 4 0 6M19 6c4 4 4 8 0 12"/></>,
  settings: <><circle cx="12" cy="12" r="3"/><path d="m19 4 2 4-4 1-2 3 1 4-4 2-2-3-4-1-2-4 4-1 2-3-1-4 4-2 2 3 4 1Z"/></>,
  send: <><path d="m4 4 17 8-17 8 3-8-3-8Z"/><path d="M7 12h14"/></>,
  stop: <rect x="6" y="6" width="12" height="12" rx="1"/>,
  mic: <><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/></>,
  web: <><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/></>,
  book: <><path d="M4 4h6c2 0 2 2 2 2v15s0-2-2-2H4V4ZM20 4h-6c-2 0-2 2-2 2v15s0-2 2-2h6V4Z"/></>,
  close: <path d="m6 6 12 12M6 18 18 6"/>,
  sun: <><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/></>,
  moon: <path d="M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z"/>,
  play: <path d="m8 5 11 7-11 7V5Z"/>,
  trash: <><path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6M14 11v6"/></>,
  chevron: <path d="m9 5 7 7-7 7"/>,
};

export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>;
}
