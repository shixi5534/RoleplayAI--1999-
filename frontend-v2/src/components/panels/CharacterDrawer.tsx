import { selectModelId } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";

const MODELS = [
  { id: "314701", name: "无名 · 初见", caption: "档案的起点" },
  { id: "314702", name: "无名 · 无尽路", caption: "雨中的回望" },
  { id: "314704", name: "无名 · 沉影探戈", caption: "另一种姿态" },
];

export function CharacterDrawer() {
  const modelId = useAppStore(selectModelId);
  const setModelId = useAppStore((state) => state.setModelId);
  return (
    <section className="panel-section">
      <div className="character-profile"><div className="profile-monogram" aria-hidden="true">無</div><div><p className="eyebrow">MS. STRANGER</p><h3>无名者</h3><p>冷静、敏锐，习惯在话语里留下未尽之意。</p></div></div>
      <h4 className="section-label">形象档案</h4>
      <div className="model-options" role="radiogroup" aria-label="选择数字人模型">{MODELS.map((model) => <button type="button" role="radio" aria-checked={modelId === model.id} key={model.id} className={modelId === model.id ? "is-selected" : ""} onClick={() => setModelId(model.id)}><span className="model-number">{model.id}</span><strong>{model.name}</strong><small>{model.caption}</small></button>)}</div>
      <p className="panel-note">表情与动作由对话情绪实时驱动；点击角色可触发互动。模型加载失败不会影响文字对话。</p>
    </section>
  );
}
