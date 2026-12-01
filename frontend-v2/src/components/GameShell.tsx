import { useEffect } from "react";
import { selectReducedMotion, selectTheme, selectDensity } from "../state/selectors";
import { useAppStore } from "../state/use-app-store";
import { SceneBackground } from "./game/SceneBackground";
import { Atmosphere } from "./game/Atmosphere";
import { Live2DStage } from "./game/Live2DStage";
import { GameHud } from "./hud/GameHud";
import { SubtitleBox } from "./dialogue/SubtitleBox";
import { Composer } from "./dialogue/Composer";
import { DrawerHost } from "./panels/DrawerHost";
import { LoadingScreen, ToastHost, SceneTransition } from "./game/FeedbackLayer";

export function GameShell() {
  const theme = useAppStore(selectTheme);
  const density = useAppStore(selectDensity);
  const reducedMotion = useAppStore(selectReducedMotion);
  const restore = useAppStore((state) => state.restore);
  const setTheme = useAppStore((state) => state.setTheme);
  const clear = useAppStore((state) => state.clear);

  useEffect(() => { void restore(); }, [restore]);
  useEffect(() => {
    document.documentElement.dataset.motion = reducedMotion ? "reduced" : "full";
  }, [reducedMotion]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (target.matches("input, textarea, select") || event.ctrlKey || event.metaKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "t") setTheme(theme === "nightrain" ? "archive" : "nightrain");
      if (key === "c" && window.confirm("确认清空本次会话记忆？")) void clear();
      if (key === "?") useAppStore.getState().setActivePanel("settings");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [theme, setTheme, clear]);

  return (
    <div className={`game-shell theme-${theme} density-${density}${reducedMotion ? " reduce-motion" : ""}`}>
      <SceneTransition>
        <div className="world-layer"><SceneBackground /><Atmosphere calm={reducedMotion || theme === "dossier"} rain={theme === "nightrain"} /></div>
        <div className="character-layer"><Live2DStage /></div>
        <GameHud />
        <div className="dialogue-bottom" data-enter><SubtitleBox /><Composer /></div>
        <DrawerHost />
        <ToastHost />
        <LoadingScreen />
      </SceneTransition>
    </div>
  );
}
