import { Icon, type IconName } from "../ui/Icon";
import { selectActivePanel, selectEmotion, selectHistory, selectScore, selectSessionError, selectSessionStatus, selectUseWeb } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";

const NAVIGATION: Array<{ panel: "chat" | "character" | "history" | "voice" | "settings"; label: string; icon: IconName }> = [
  { panel: "chat", label: "对话", icon: "chat" },
  { panel: "character", label: "角色", icon: "character" },
  { panel: "history", label: "档案", icon: "history" },
  { panel: "voice", label: "声音", icon: "voice" },
  { panel: "settings", label: "设置", icon: "settings" },
];
const EMOTION_LABELS: Record<string, string> = {
  happy: "愉悦", sad: "低落", angry: "愤怒", anxious: "不安", surprise: "惊讶", fear: "恐惧",
  neutral: "平静", love: "亲近", grateful: "感激", excited: "兴奋", disappointed: "失落",
  lonely: "孤独", embarrassed: "羞涩", confused: "疑惑", sleepy: "困倦",
};

export function GameHud() {
  const activePanel = useAppStore(selectActivePanel);
  const emotion = useAppStore(selectEmotion);
  const score = useAppStore(selectScore);
  const history = useAppStore(selectHistory);
  const status = useAppStore(selectSessionStatus);
  const error = useAppStore(selectSessionError);
  const useWeb = useAppStore(selectUseWeb);
  const setActivePanel = useAppStore((state) => state.setActivePanel);
  return (
    <>
      <header className="game-header hud-layer" data-enter>
        <div className="brand-mark" aria-hidden="true">R</div>
        <div className="brand-copy"><span>ROLEPLAY ARCHIVE</span><strong>无名者</strong></div>
        <div className="engine-status"><i />{status === "streaming" ? "正在记录" : status === "preparing" ? "正在检索" : error ? "连接异常" : "档案室 · 01"}</div>
      </header>
      <nav className="side-navigation hud-layer" data-enter aria-label="主导航">
        {NAVIGATION.map(({ panel, label, icon }) => (
          <button key={panel} type="button" className={activePanel === panel ? "is-active" : ""} aria-current={activePanel === panel ? "page" : undefined} onClick={() => setActivePanel(panel === "chat" ? null : panel)}>
            <Icon name={icon} /><span>{label}</span>
          </button>
        ))}
      </nav>
      <aside className="chapter-card hud-layer" data-enter aria-label="当前档案状态">
        <div className="card-thread" aria-hidden="true" />
        <p className="eyebrow">ST. PAVLOV · 01</p>
        <h2>基金会大厅</h2>
        <p className="chapter-quote">“光线穿过高窗，档案在这里等待。”</p>
        <dl>
          <div><dt>角色</dt><dd>无名者</dd></div>
          <div><dt>模型</dt><dd>服务端配置</dd></div>
          <div><dt>记忆</dt><dd>{history.length} 条记录</dd></div>
          <div><dt>检索</dt><dd>{useWeb ? "联网 ·  lore" : "lore · 记忆"}</dd></div>
        </dl>
        <div className="emotion-reading">
          <span>当前情绪</span><strong>{EMOTION_LABELS[emotion] || emotion}</strong>
          <div className="emotion-meter" aria-label={`情绪强度 ${Math.round(score * 100)}%`}><span style={{ width: `${Math.round(score * 100)}%` }} /></div>
        </div>
        <span className="archive-stamp" aria-hidden="true">ACTIVE</span>
      </aside>
    </>
  );
}
