import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { RotateCw, Shirt, X } from "lucide-react";
import {
  LIVE2D_MODELS,
  buildLive2DExpressionViews,
  buildLive2DMotionViews,
  findLive2DModel,
  type StageCapabilities,
  type StageHandle,
} from "../lib/model-catalog";
import { Live2DStage } from "./Live2DStage";

interface Props {
  modelId: string;
  onModelChange: (id: string) => void;
  hidden: boolean;
  onHide: () => void;
  onShow: () => void;
  onCapabilities: (caps: StageCapabilities | null) => void;
  onInteractLine: (text: string) => void;
  say: string;
  speaking: boolean;
}

/**
 * 舞台（视觉小说式排布）：
 *   左半 —— 她说的那句话（大字，垂直居中）；
 *   右半 —— Live2D 人物整身落地（脚踩在底部，不再裁下摆）；
 *   最下 —— 一条神情 / 动作药丸。
 * 三者在同一个 flex 列里，互不压叠。
 */
export const StageWindow = forwardRef<StageHandle, Props>(function StageWindow(
  { modelId, onModelChange, hidden, onHide, onShow, onInteractLine, say, speaking },
  ref,
) {
  const stageRef = useRef<StageHandle>(null);
  const [caps, setCaps] = useState<StageCapabilities | null>(null);
  const [picker, setPicker] = useState(false);
  const def = findLive2DModel(modelId);

  useImperativeHandle(
    ref,
    () => ({
      applyEmotion: (emotion, score) => stageRef.current?.applyEmotion(emotion, score),
      playExpression: (name) => stageRef.current?.playExpression(name),
      playMotion: (name, priority) => stageRef.current?.playMotion(name, priority) ?? false,
      interact: () => stageRef.current?.interact(),
    }),
    [],
  );

  useEffect(() => {
    setCaps(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelId]);

  if (hidden) {
    return (
      <div className="restore glass-soft">
        <button type="button" className="txt" onClick={onShow}>
          Live2D 已收起 · 唤回
        </button>
        <small>{def.name}</small>
      </div>
    );
  }

  const expressions = caps ? buildLive2DExpressionViews(caps.expressions) : [];
  const motions = caps ? buildLive2DMotionViews(caps.motions).slice(0, 4) : [];

  return (
    <div className="win">
      <div className="win-row">
        <div className="win-say">
          {say ? (
            <p className={`say ${speaking ? "is-speaking" : ""}`} aria-live="polite">
              {say}
            </p>
          ) : (
            <p className="say is-placeholder">……</p>
          )}
        </div>

        <div className="win-stage">
          <div className="win-canvas">
            <Live2DStage
              ref={stageRef}
              model={def}
              cover
              onCapabilities={setCaps}
              onInteract={(stage) => {
                if (stage.text) onInteractLine(stage.text);
              }}
            />
          </div>
          <div className="win-tools">
            <button type="button" onClick={() => setPicker((v) => !v)} aria-expanded={picker} aria-label="换造型" title="换造型">
              <Shirt size={14} />
            </button>
            <button type="button" onClick={onHide} aria-label="收起 Live2D" title="收起 Live2D">
              <X size={15} />
            </button>
          </div>
          {picker && (
            <div className="win-picker" role="menu" aria-label="造型">
              {LIVE2D_MODELS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={item.id === modelId}
                  className={item.id === modelId ? "is-on" : ""}
                  onClick={() => {
                    onModelChange(item.id);
                    setPicker(false);
                  }}
                >
                  {item.name}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="dockbar">
        {expressions.map((item) => (
          <button key={item.id} type="button" className="chip" onClick={() => stageRef.current?.playExpression(item.id)}>
            {item.label}
          </button>
        ))}
        {motions.length > 0 && <span className="dockbar-sep dockbar-hide-sm" aria-hidden="true" />}
        {motions.map((item) => (
          <button key={item.id} type="button" className="chip is-quiet dockbar-hide-sm" onClick={() => stageRef.current?.playMotion(item.id, 3)}>
            {item.label}
          </button>
        ))}
        <span className="dockbar-sep" aria-hidden="true" />
        <button type="button" className="chip is-do" onClick={() => stageRef.current?.interact()}>
          <RotateCw size={11} /> 互动
        </button>
      </div>
    </div>
  );
});
