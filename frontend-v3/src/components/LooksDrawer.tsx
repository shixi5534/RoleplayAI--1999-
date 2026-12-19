import { useMemo, useState } from "react";
import { Check, Shirt, Sparkles, WandSparkles, PersonStanding } from "lucide-react";
import { DrawerShell } from "./DrawerShell";
import {
  LIVE2D_MODELS,
  SPINE_MODELS,
  live2DModelDetail,
  sameLook,
  type StageLook,
} from "../lib/model-catalog";

interface Props {
  look: StageLook;
  onApply: (look: StageLook) => void;
  onClose: () => void;
}

/**
 * 造型衣橱（2026-12-17）：三套 Live2D 立绘 + 三只 Spine 小人。
 * 这里是「陈列与换装台」——选中即换上舞台（真模型立刻加载），本抽屉本身不渲染预览，
 * 避免与舞台同时开第二个 WebGL 上下文（Spine 是单例渲染器，同时跑两份会互相顶掉）。
 */
export function LooksDrawer({ look, onApply, onClose }: Props) {
  const [pending, setPending] = useState<StageLook>(look);
  // 当前舞台造型的详情；仅用于页头一行小字。
  const activeName =
    look.kind === "live2d"
      ? LIVE2D_MODELS.find((m) => m.id === look.id)?.name
      : SPINE_MODELS.find((m) => m.id === look.id)?.name;

  const live2dCards = useMemo(
    () =>
      LIVE2D_MODELS.map((model) => ({
        model,
        detail: live2DModelDetail(model),
        expressions: model.expressionCount,
        motions: model.motionCount,
      })),
    [],
  );

  return (
    <DrawerShell
      eyebrow="WARDROBE · 造型衣橱"
      title="她今天想以什么样子见你"
      subtitle="三套 Live2D 立绘与三只 Spine 小人共用同一个舞台。选中即换装，舞台上的神情与动作菜单会随造型重新列队。"
      icon={<Shirt size={22} />}
      size="xl"
      onClose={onClose}
      headerExtra={
        <div className="looks-active-chip" title="当前舞台上的造型">
          <small>当前造型</small>
          <b>{activeName ?? look.id}</b>
        </div>
      }
    >
      <div className="looks-stack">
        <section className="looks-section" aria-labelledby="looks-live2d-title">
          <div className="looks-heading">
            <span className="looks-heading-icon" aria-hidden="true">
              <WandSparkles size={16} />
            </span>
            <div>
              <h3 id="looks-live2d-title">Live2D 立绘 · 三套</h3>
              <p>舞台级的半身立绘。每套的神情与动作清单是从它自己的 model3.json 读出来的，哪套有哪套没有，一眼可见。</p>
            </div>
            <span className="looks-count">{LIVE2D_MODELS.length} 套</span>
          </div>
          <div className="looks-grid" role="group" aria-label="Live2D 立绘造型">
            {live2dCards.map(({ model, detail }) => {
              const active = look.kind === "live2d" && look.id === model.id;
              const picked = sameLook(pending, { kind: "live2d", id: model.id });
              return (
                <button
                  key={model.id}
                  type="button"
                  aria-pressed={picked}
                  aria-label={`${model.name}，${model.subtitle}`}
                  className={`look-card ${active ? "is-active" : ""} ${picked ? "is-picked" : ""}`}
                  onClick={() => setPending({ kind: "live2d", id: model.id })}
                >
                  <span className="look-card-top">
                    <span className="look-emblem" aria-hidden="true">
                      {model.glyph}
                    </span>
                    <span className="look-card-title">
                      <b>{model.name}</b>
                      <small>LIVE2D · {model.id}</small>
                    </span>
                    {active && (
                      <span className="look-badge">
                        <Check size={11} /> 舞台上
                      </span>
                    )}
                  </span>
                  <span className="look-card-sub">{model.subtitle}</span>
                  <span className="look-stats">
                    <em>
                      <b>{model.expressionCount}</b> 神情
                    </em>
                    <em>
                      <b>{model.motionCount}</b> 动作组
                    </em>
                  </span>
                  <span className="look-traits">
                    {model.traits.map((trait) => (
                      <span key={trait}>{trait}</span>
                    ))}
                  </span>
                  <span className="look-chips" aria-label="神情清单">
                    {detail.expressions.map((item) => (
                      <i key={item.id}>{item.label}</i>
                    ))}
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        <section className="looks-section" aria-labelledby="looks-spine-title">
          <div className="looks-heading">
            <span className="looks-heading-icon" aria-hidden="true">
              <PersonStanding size={16} />
            </span>
            <div>
              <h3 id="looks-spine-title">Spine 小人 · 三只</h3>
              <p>桌面伴侣用的那种骨骼动画。动画清单以 .skel 实测为准：简化版（314701_s）只有一段 idle，画面是一只手箱与灯；另外两只是完整版人形小人。</p>
            </div>
            <span className="looks-count">{SPINE_MODELS.length} 只</span>
          </div>
          <div className="looks-grid looks-grid-spine" role="group" aria-label="Spine 小人造型">
            {SPINE_MODELS.map((model) => {
              const active = look.kind === "spine" && look.id === model.id;
              const picked = sameLook(pending, { kind: "spine", id: model.id });
              return (
                <button
                  key={model.id}
                  type="button"
                  aria-pressed={picked}
                  aria-label={`${model.name}，${model.subtitle}`}
                  className={`look-card look-card-spine ${active ? "is-active" : ""} ${picked ? "is-picked" : ""}`}
                  onClick={() => setPending({ kind: "spine", id: model.id })}
                >
                  <span className="look-card-top">
                    <span className="look-emblem" aria-hidden="true">
                      {model.glyph}
                    </span>
                    <span className="look-card-title">
                      <b>{model.name}</b>
                      <small>SPINE · {model.id}</small>
                    </span>
                    {active && (
                      <span className="look-badge">
                        <Check size={11} /> 舞台上
                      </span>
                    )}
                  </span>
                  <span className="look-card-sub">{model.subtitle}</span>
                  <span className="look-traits">
                    {model.traits.map((trait) => (
                      <span key={trait}>{trait}</span>
                    ))}
                  </span>
                  <span className="look-note">
                    <Sparkles size={11} /> 换上后，神情菜单改为情绪动画，动作菜单改为骨骼动画
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        <footer className="looks-footer">
          <span className="looks-footer-copy">
            <b>选中的造型</b>
            <small>
              {pending.kind === "live2d"
                ? `Live2D · ${LIVE2D_MODELS.find((m) => m.id === pending.id)?.name ?? pending.id}`
                : `Spine · ${SPINE_MODELS.find((m) => m.id === pending.id)?.name ?? pending.id}`}
              {sameLook(pending, look) ? "（就是现在舞台上的这套）" : ""}
            </small>
          </span>
          <button
            type="button"
            className="btn-primary"
            disabled={sameLook(pending, look)}
            onClick={() => {
              onApply(pending);
              onClose();
            }}
          >
            <Check size={14} /> 换上这套造型
          </button>
        </footer>
      </div>
    </DrawerShell>
  );
}
