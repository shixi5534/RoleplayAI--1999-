import { useEffect, useRef } from "react";
import { gsap } from "gsap";
import { selectActivePanel, selectReducedMotion } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";
import { HistoryDrawer } from "./HistoryDrawer";
import { CharacterDrawer } from "./CharacterDrawer";
import { VoiceDrawer } from "./VoiceDrawer";
import { SettingsDrawer } from "./SettingsDrawer";
import { Icon } from "../ui/Icon";

const TITLES = { character: "角色档案", history: "会话档案", voice: "声音设置", settings: "界面设置" } as const;

export function DrawerHost() {
  const activePanel = useAppStore(selectActivePanel);
  const reducedMotion = useAppStore(selectReducedMotion);
  const setActivePanel = useAppStore((state) => state.setActivePanel);
  const drawerRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!activePanel || activePanel === "chat") return;
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const element = drawerRef.current;
    if (element && !reducedMotion) gsap.fromTo(element, { x: 36, opacity: 0 }, { x: 0, opacity: 1, duration: 0.35, ease: "power2.out" });
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setActivePanel(null);
      if (event.key !== "Tab" || !element) return;
      const focusable = Array.from(element.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]'));
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previous?.focus();
    };
  }, [activePanel, reducedMotion, setActivePanel]);

  if (!activePanel || activePanel === "chat") return null;
  return (
    <div className="drawer-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setActivePanel(null); }}>
      <aside ref={drawerRef} className="drawer-panel" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
        <header className="drawer-header"><div><p className="eyebrow">PERSONAL ARCHIVE</p><h2 id="drawer-title">{TITLES[activePanel]}</h2></div><button ref={closeRef} type="button" className="icon-button" aria-label="关闭面板" onClick={() => setActivePanel(null)}><Icon name="close" /></button></header>
        <div className="drawer-content">
          {activePanel === "character" && <CharacterDrawer />}
          {activePanel === "history" && <HistoryDrawer />}
          {activePanel === "voice" && <VoiceDrawer />}
          {activePanel === "settings" && <SettingsDrawer />}
        </div>
        <div className="drawer-footer"><span>ESC 关闭</span><span aria-hidden="true">— R1999 ARCHIVE —</span></div>
      </aside>
    </div>
  );
}
