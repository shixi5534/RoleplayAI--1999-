import { selectDensity, selectReducedMotion, selectTemperature, selectTheme } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";

export function SettingsDrawer() {
  const theme = useAppStore(selectTheme);
  const density = useAppStore(selectDensity);
  const reducedMotion = useAppStore(selectReducedMotion);
  const temperature = useAppStore(selectTemperature);
  const actions = useAppStore.getState();
  return (
    <section className="panel-section">
      <fieldset className="setting-group"><legend>场景色调</legend><div className="segmented-control">{(["archive", "nightrain", "salon", "dossier"] as const).map((item) => <button type="button" key={item} aria-pressed={theme === item} onClick={() => actions.setTheme(item)}>{({ archive: "档案", nightrain: "夜雨", salon: "沙龙", dossier: "卷宗" })[item]}</button>)}</div></fieldset>
      <fieldset className="setting-group"><legend>信息密度</legend><div className="segmented-control">{(["compact", "standard", "roomy"] as const).map((item) => <button type="button" key={item} aria-pressed={density === item} onClick={() => actions.setDensity(item)}>{({ compact: "紧凑", standard: "标准", roomy: "舒展" })[item]}</button>)}</div></fieldset>
      <label className="range-setting"><span>生成温度 <strong>{temperature.toFixed(2)}</strong></span><input type="range" min="0" max="1.5" step="0.05" value={temperature} onChange={(event) => actions.setTemperature(Number(event.target.value))} /><small>温度越高，表达越自由；越低则更稳定。</small></label>
      <label className="setting-row"><span><strong>减少动态效果</strong><small>关闭雨丝、粒子和位移动画</small></span><input type="checkbox" checked={reducedMotion} onChange={(event) => actions.setReducedMotion(event.target.checked)} /></label>
      <div className="settings-about"><p className="eyebrow">FRONTEND V2</p><p>旧版聊天页与桌宠保持不变。当前场景为圣洛夫基金会大厅，素材来源与使用限制记录在项目 README。</p></div>
    </section>
  );
}
