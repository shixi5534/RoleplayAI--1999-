import { useEffect, useId, useRef, useState } from "react";
import {
  AudioLines,
  ChevronDown,
  Eye,
  EyeOff,
  Maximize2,
  MessageCircleHeart,
  Minimize2,
  Quote,
  Shirt,
  Smile,
  Sparkles,
  UserRound,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import type { CharacterCard, CharacterSummary } from "../types";
import { emotionLabel, primaryName, secondaryName } from "../lib/utils";
import {
  SPINE_EMOTION_VIEWS,
  buildLive2DExpressionViews,
  buildLive2DMotionViews,
  buildSpineMotionViews,
  findLive2DModel,
  findSpineModel,
  lookName,
  type StageCapabilities,
  type StageLook,
} from "../lib/model-catalog";
import { Live2DStage, type Live2DHandle } from "./Live2DStage";
import { SpineStage } from "./SpineStage";

export interface InteractPayload {
  text?: string;
  tts?: string;
  motion?: string;
  expression?: string;
}

interface Props {
  character: CharacterSummary | null;
  card: CharacterCard | null;
  bubbleText: string;
  emotion: string;
  speaking: boolean;
  muted: boolean;
  ambient: boolean;
  immersive: boolean;
  onToggleMute: () => void;
  onToggleAmbient: () => void;
  onToggleImmersive: () => void;
  onOpenCharacters: () => void;
  onSpeak: (text: string) => void;
  onInteract: (stage: InteractPayload) => void;
  onReadyChange: (ready: boolean) => void;
  /** 外部持有的 Live2D 句柄（App 用它驱动表情/动作）。
   *
   *  ⚠️ 2026-12-15 修：App 里 `l2dRef.current?.applyEmotion(...)` 永远是 null ——
   *  Stage 没有把 ref 透传出去，它自己内部还另建了一个 useRef 传给
   *  Live2DStage。于是「emotion 事件驱动表情」这条主线在 v3 里完全失效
   *  （流式每个 emotion/chunk/done 都调了个空对象），只能靠刷新恢复历史表情。
   *  现在由 App 把 ref 传进来，Stage 内部沿用同一个对象（不传时自己建）。 */
  l2dRef?: React.RefObject<Live2DHandle>;
  /** 当前造型：三套 Live2D 立绘之一，或三只 Spine 小人之一（localStorage 持久化）。 */
  look: StageLook;
  /** 当前造型上报的真实能力（神情名 / 动作组名）；切换造型后由舞台重新上报。 */
  capabilities: StageCapabilities | null;
  onCapabilitiesChange: (caps: StageCapabilities | null) => void;
  /** 打开「造型衣橱」抽屉 */
  onOpenLooks: () => void;
}

const STARS = Array.from({ length: 46 }, (_, index) => {
  const a = Math.sin(index * 127.1) * 43758.5453;
  const b = Math.sin(index * 311.7) * 18257.213;
  return {
    x: Math.abs(a - Math.floor(a)) * 100,
    y: Math.abs(b - Math.floor(b)) * 100,
    size: 1 + (index % 5) * 0.36,
    delay: (index % 9) * 0.42,
    bright: index % 6 === 0,
  };
});

export function Stage({
  character,
  card,
  bubbleText,
  emotion,
  speaking,
  muted,
  ambient,
  immersive,
  onToggleMute,
  onToggleAmbient,
  onToggleImmersive,
  onOpenCharacters,
  onSpeak,
  onInteract,
  onReadyChange,
  l2dRef: externalL2dRef,
  look,
  capabilities,
  onCapabilitiesChange,
  onOpenLooks,
}: Props) {
  // 外部传入的 ref 优先（App 用它驱动情绪表情）；独立使用 Stage 时自建。
  const ownL2dRef = useRef<Live2DHandle>(null);
  const l2dRef = externalL2dRef ?? ownL2dRef;
  const [popover, setPopover] = useState<"expression" | "motion" | null>(null);
  const [ready, setReady] = useState(false);
  const [lineDismissed, setLineDismissed] = useState(false);
  // WAI-ARIA APG menu button：触发按钮 / 菜单节点，以及唯一的 id 供 aria-controls 使用。
  const expressionTriggerRef = useRef<HTMLButtonElement>(null);
  const motionTriggerRef = useRef<HTMLButtonElement>(null);
  const expressionMenuRef = useRef<HTMLDivElement>(null);
  const motionMenuRef = useRef<HTMLDivElement>(null);
  const expressionMenuId = useId();
  const motionMenuId = useId();
  const name = character ? primaryName(character.name) : "无名者";
  const latin = character ? secondaryName(character.name) || "Ms. Stranger" : "Ms. Stranger";
  const isSpine = look.kind === "spine";
  // 只采信「当前造型」上报的能力；切换瞬间旧造型的清单不能残留。
  const liveCaps =
    capabilities && capabilities.kind === look.kind && capabilities.modelId === look.id ? capabilities : null;
  const expressionViews = !liveCaps
    ? []
    : isSpine
      ? SPINE_EMOTION_VIEWS.filter((item) => liveCaps.expressions.includes(item.id))
      : buildLive2DExpressionViews(liveCaps.expressions);
  const motionViews = !liveCaps
    ? []
    : isSpine
      ? buildSpineMotionViews(liveCaps.motions)
      : buildLive2DMotionViews(liveCaps.motions);
  const lookCaption = isSpine ? findSpineModel(look.id).name : findLive2DModel(look.id).name;

  useEffect(() => {
    setLineDismissed(false);
    setPopover(null);
  }, [character?.id, bubbleText]);

  // 换造型：关掉还开着的菜单（旧按钮清单已失效），ready 由新舞台重新上报。
  useEffect(() => {
    setPopover(null);
    setReady(false);
  }, [look.kind, look.id]);

  useEffect(() => {
    if (!popover) return;
    // 打开时把焦点移到菜单第一个 menuitem（菜单已随本次渲染挂载）。
    const menu = popover === "expression" ? expressionMenuRef.current : motionMenuRef.current;
    const firstItem = menu?.querySelector<HTMLElement>('[role="menuitem"]:not([disabled])');
    firstItem?.focus();
    const close = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // 有模态层（抽屉/确认框）开着时，Esc 属于那一层，不顺手关掉舞台菜单。
      if (document.querySelector('[aria-modal="true"]')) return;
      const activeElement = document.activeElement;
      const focusInsideMenu = !!menu && !!activeElement && menu.contains(activeElement);
      setPopover(null);
      // Esc 关闭时把焦点还给触发按钮；焦点已经掉到 body 的情况也一并拉回。
      if (focusInsideMenu || !activeElement || activeElement === document.body) {
        (popover === "expression" ? expressionTriggerRef : motionTriggerRef).current?.focus();
      }
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [popover]);

  /** 菜单内的 roving focus：ArrowDown/ArrowUp 循环，Home/End 直达首尾。 */
  const onMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).filter((item) => !item.hasAttribute("disabled") && item.getAttribute("aria-disabled") !== "true");
    if (items.length === 0) return;
    const current = items.indexOf(document.activeElement as HTMLElement);
    let nextIndex: number;
    if (event.key === "ArrowDown") nextIndex = current < 0 ? 0 : (current + 1) % items.length;
    else if (event.key === "ArrowUp") nextIndex = current < 0 ? items.length - 1 : (current - 1 + items.length) % items.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = items.length - 1;
    else return;
    event.preventDefault();
    items[nextIndex]?.focus();
  };

  return (
    <main className={`stage ${immersive ? "is-immersive" : ""}`} aria-label="角色舞台">
      <header className="stage-header">
        <div className="stage-title">
          <span className="eyebrow">
            <i className="live-dot" /> {isSpine ? "SPINE · 小人" : "LIVE2D · PRESENT"}
          </span>
          <div className="stage-name-row">
            <h1>{name}</h1>
            <span className="stage-name-latin">{latin}</span>
          </div>
          <button
            type="button"
            className="stage-look-link"
            onClick={onOpenLooks}
            title={`当前造型：${lookCaption}（点击打开造型衣橱）`}
          >
            <Shirt size={12} />
            <span>造型 · {lookCaption}</span>
          </button>
        </div>
        <div className="stage-header-actions">
          <button
            type="button"
            className={`icon-btn soft ${ambient ? "is-on" : ""}`}
            onClick={onToggleAmbient}
            title={ambient ? "关闭星尘氛围" : "开启星尘氛围"}
            aria-label={ambient ? "关闭星尘氛围" : "开启星尘氛围"}
            aria-pressed={ambient}
          >
            {ambient ? <Eye size={17} /> : <EyeOff size={17} />}
          </button>
          <button
            type="button"
            className="stage-immersive-btn"
            onClick={onToggleImmersive}
            title={immersive ? "退出沉浸模式（Esc）" : "进入沉浸模式"}
          >
            {immersive ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            <span>{immersive ? "回到沙龙" : "沉浸"}</span>
          </button>
        </div>
      </header>

      <section className={`stage-scene ${ambient ? "has-ambient" : ""}`} aria-label="月下沙龙场景">
        <div className="scene-wash wash-one" aria-hidden="true" />
        <div className="scene-wash wash-two" aria-hidden="true" />
        <div className="scene-arch" aria-hidden="true">
          <span className="arch-line" />
          <span className="arch-line inner" />
          <span className="arch-star star-a" />
          <span className="arch-star star-b" />
          <span className="arch-star star-c" />
        </div>
        <svg className="celestial-map" viewBox="0 0 600 600" aria-hidden="true">
          <defs>
            <linearGradient id="orbitGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stopColor="#e9dccd" stopOpacity=".7" />
              <stop offset=".55" stopColor="#db6f39" stopOpacity=".22" />
              <stop offset="1" stopColor="#e2a15f" stopOpacity=".45" />
            </linearGradient>
            <radialGradient id="haloGrad">
              <stop offset="0" stopColor="#db6f39" stopOpacity=".22" />
              <stop offset=".55" stopColor="#b55829" stopOpacity=".08" />
              <stop offset="1" stopColor="#7a3d1c" stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="300" cy="286" r="242" fill="url(#haloGrad)" />
          <circle cx="300" cy="286" r="224" stroke="url(#orbitGrad)" strokeWidth=".8" fill="none" />
          <circle
            cx="300"
            cy="286"
            r="188"
            stroke="url(#orbitGrad)"
            strokeWidth=".7"
            strokeDasharray="1 9"
            fill="none"
            className="orbit-slow"
          />
          <circle cx="300" cy="286" r="148" stroke="#e9dccd" strokeOpacity=".16" strokeWidth=".7" fill="none" />
          <ellipse cx="300" cy="286" rx="268" ry="107" stroke="#e9dccd" strokeOpacity=".16" strokeWidth=".75" fill="none" transform="rotate(-25 300 286)" />
          <ellipse cx="300" cy="286" rx="268" ry="107" stroke="#db6f39" strokeOpacity=".22" strokeWidth=".7" fill="none" transform="rotate(31 300 286)" />
          <g stroke="url(#orbitGrad)" strokeWidth="1" strokeLinecap="round">
            <path d="M300 47v16M300 509v16M61 286h16M523 286h16" />
            <path d="m131 117 10 11M459 444l10 11M469 117l-10 11M141 444l-10 11" opacity=".65" />
          </g>
          <g fill="#f3ead9">
            <circle cx="76" cy="286" r="2.3" />
            <circle cx="490" cy="195" r="1.8" opacity=".7" />
            <circle cx="454" cy="420" r="1.4" opacity=".65" />
            <circle cx="178" cy="120" r="1.7" opacity=".75" />
            <circle cx="384" cy="78" r="2" />
          </g>
        </svg>

        <svg className="scene-moon" viewBox="0 0 120 120" aria-hidden="true">
          <defs>
            <linearGradient id="moonGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stopColor="#fff6e4" />
              <stop offset=".55" stopColor="#ecd9b8" />
              <stop offset="1" stopColor="#cf9a63" />
            </linearGradient>
          </defs>
          <circle cx="64" cy="64" r="42" fill="url(#moonGrad)" opacity=".07" />
          <path
            d="M76 22a40 40 0 1 0 22 73.7 35 35 0 1 1-22-73.7Z"
            fill="url(#moonGrad)"
          />
          <path d="m83 33 2.4 6.4 6.5 2.4-6.5 2.4L83 50.6l-2.4-6.4-6.5-2.4 6.5-2.4Z" fill="#f7f2e5" />
        </svg>

        <div className="star-dust" aria-hidden="true">
          {STARS.map((star, index) => (
            <i
              key={index}
              className={star.bright ? "is-bright" : ""}
              style={{
                left: `${star.x}%`,
                top: `${star.y}%`,
                width: star.size,
                height: star.size,
                animationDelay: `${star.delay}s`,
              }}
            />
          ))}
        </div>

        <span className="scene-caption scene-caption-left" aria-hidden="true">ST. PAVLOV · 01</span>
        <span className="scene-caption scene-caption-right" aria-hidden="true">MOONLIT SALON</span>

        {ambient && (
          <div className="scene-motes" aria-hidden="true">
            {Array.from({ length: 12 }, (_, i) => (
              <span
                key={i}
                style={
                  {
                    "--mx": `${8 + ((i * 37) % 84)}%`,
                    "--mdelay": `${(i % 7) * 1.3}s`,
                    "--mduration": `${8 + (i % 5) * 1.8}s`,
                    "--msize": `${2 + (i % 4)}px`,
                  } as React.CSSProperties
                }
              />
            ))}
          </div>
        )}

        <div className={`character-presence ${speaking ? "is-speaking" : ""}`}>
          <div className="character-backlight" aria-hidden="true" />
          {look.kind === "live2d" ? (
            <Live2DStage
              key={`live2d-${look.id}`}
              ref={l2dRef}
              model={findLive2DModel(look.id)}
              className="stage-live2d"
              onInteract={(stage) => onInteract(stage)}
              onCapabilities={onCapabilitiesChange}
              onReadyChange={(nextReady) => {
                setReady(nextReady);
                onReadyChange(nextReady);
              }}
            />
          ) : (
            <SpineStage
              key={`spine-${look.id}`}
              ref={l2dRef}
              model={findSpineModel(look.id)}
              className="stage-live2d"
              onInteract={(stage) => onInteract(stage)}
              onCapabilities={onCapabilitiesChange}
              onReadyChange={(nextReady) => {
                setReady(nextReady);
                onReadyChange(nextReady);
              }}
            />
          )}
          <div className="character-plinth" aria-hidden="true">
            <span />
            <i />
          </div>
        </div>

        {!lineDismissed && bubbleText && (
          <div className="speech-bubble" key={bubbleText}>
            <div className="speech-bubble-head">
              <span>
                <Quote size={12} fill="currentColor" /> {name} 轻声说
              </span>
              <button
                type="button"
                aria-label="收起这句话"
                title="收起"
                onClick={() => setLineDismissed(true)}
              >
                <X size={13} />
              </button>
            </div>
            <p>{bubbleText}</p>
            <button
              type="button"
              className="bubble-listen"
              onClick={() => onSpeak(bubbleText)}
              title="朗读这句话"
              aria-label="朗读这句话"
            >
              <AudioLines size={13} />
            </button>
          </div>
        )}

        <div className="chapter-card" aria-hidden="true">
          <span>ACT I</span>
          <b>月下沙龙</b>
          <i />
          <small>THE HOUR BETWEEN DUSK &amp; DAWN</small>
        </div>
      </section>

      <footer className="stage-footer">
        <div className="stage-dock" role="toolbar" aria-label="舞台互动">
          <button
            type="button"
            className="dock-btn dock-primary"
            onClick={() => l2dRef.current?.interact()}
          >
            <Sparkles size={17} />
            <span>互动一下</span>
          </button>
          <div className="dock-divider" />
          <div className="dock-popover-wrap">
            <button
              ref={expressionTriggerRef}
              type="button"
              className={`dock-btn ${popover === "expression" ? "is-active" : ""}`}
              onClick={() => setPopover((value) => (value === "expression" ? null : "expression"))}
              aria-expanded={popover === "expression"}
              aria-haspopup="menu"
              aria-controls={popover === "expression" ? expressionMenuId : undefined}
            >
              <Smile size={17} />
              <span>神情</span>
              <ChevronDown size={12} />
            </button>
            {popover === "expression" && (
              <div
                ref={expressionMenuRef}
                id={expressionMenuId}
                className="stage-popover"
                role="menu"
                aria-label="切换神情"
                onKeyDown={onMenuKeyDown}
              >
                <div className="popover-heading">
                  <span>此刻的神情</span>
                  <small>{isSpine ? "MOOD · 小人情绪动画" : "EXPRESSION"}</small>
                </div>
                {expressionViews.length === 0 ? (
                  <p className="popover-empty" role="status">
                    {ready ? "这套造型没有可选的神情。" : "造型还在醒来，请稍候…"}
                  </p>
                ) : (
                  <div className="expression-grid">
                    {expressionViews.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        role="menuitem"
                        data-expression={item.id}
                        onClick={() => {
                          l2dRef.current?.playExpression(item.id);
                          setPopover(null);
                          // 菜单卸载后焦点不能掉到 body：按 APG menu-button 模式还给触发按钮。
                          expressionTriggerRef.current?.focus();
                        }}
                      >
                        <i>{item.glyph}</i>
                        <span>{item.label}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          <div className="dock-popover-wrap">
            <button
              ref={motionTriggerRef}
              type="button"
              className={`dock-btn ${popover === "motion" ? "is-active" : ""}`}
              onClick={() => setPopover((value) => (value === "motion" ? null : "motion"))}
              aria-expanded={popover === "motion"}
              aria-haspopup="menu"
              aria-controls={popover === "motion" ? motionMenuId : undefined}
            >
              <MessageCircleHeart size={17} />
              <span>动作</span>
              <ChevronDown size={12} />
            </button>
            {popover === "motion" && (
              <div
                ref={motionMenuRef}
                id={motionMenuId}
                className="stage-popover motion-popover"
                role="menu"
                aria-label="播放动作"
                onKeyDown={onMenuKeyDown}
              >
                <div className="popover-heading">
                  <span>{isSpine ? "让小偶动一动" : "一个微小的动作"}</span>
                  <small>{isSpine ? "GESTURE · 骨骼动画" : "GESTURE"}</small>
                </div>
                {motionViews.length === 0 ? (
                  <p className="popover-empty" role="status">
                    {ready ? "这套造型没有可选的动作。" : "造型还在醒来，请稍候…"}
                  </p>
                ) : (
                  <div className="motion-list">
                    {motionViews.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        role="menuitem"
                        data-motion={item.id}
                        onClick={() => {
                          l2dRef.current?.playMotion(item.id, 2);
                          setPopover(null);
                          // 菜单卸载后焦点不能掉到 body：按 APG menu-button 模式还给触发按钮。
                          motionTriggerRef.current?.focus();
                        }}
                      >
                        <i />
                        {item.label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          <button type="button" className="dock-btn" onClick={() => onSpeak(bubbleText)}>
            <AudioLines size={17} />
            <span>朗读</span>
          </button>
          <button
            type="button"
            className={`dock-btn ${muted ? "is-muted" : ""}`}
            onClick={onToggleMute}
            title={muted ? "取消静音" : "静音"}
          >
            {muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
            <span>{muted ? "已静音" : "有声"}</span>
          </button>
        </div>
        <div className="stage-mood-line">
          <span className="mood-chip">
            <i className={`mood-dot mood-${emotion}`} />
            心绪 · {emotionLabel(emotion)}
          </span>
          <span className="mood-separator" />
          <span>{ready ? "月下相伴中" : "等待醒来"}</span>
          <button type="button" className="text-link" onClick={onOpenCharacters}>
            <UserRound size={13} /> 更换角色
          </button>
        </div>
      </footer>
    </main>
  );
}
