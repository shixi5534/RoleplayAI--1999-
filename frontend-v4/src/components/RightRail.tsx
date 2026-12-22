import { useState } from "react";
import { ChevronRight, Gauge } from "lucide-react";
import type { LLMConfig, VoiceCapabilities } from "../types";
import type { DrawerTab } from "../lib/window-model";
import { FeedbackForm, ProbeList, StatusStrip } from "./StatusPanel";

interface Props {
  config: LLMConfig | null;
  voice: VoiceCapabilities | null;
  useWeb: boolean;
  serverOnline: boolean;
  emotionLabel: string;
  lookName: string;
  speaking: boolean;
  canSpeak: boolean;
  onToggleWeb: () => void;
  onSpeak: () => void;
  pinned: boolean;
  onTogglePin: () => void;
  onHoverChange: (hover: boolean) => void;
  /** 右侧面板打开的页签：读数 / 回馈 / 测试（与左栏的 tab 互不影响） */
  tab: "status" | "feedback" | "probe";
  onTab: (tab: "status" | "feedback" | "probe") => void;
  className?: string;
}

/**
 * 右侧抽屉：平时收在画面外，只露一枚凸出的小标签（读数图标）。
 * 悬停 / 点击后从右边滑出：模型、语音、联网、服务、此刻、朗读，下面还有「回馈 · 测试」。
 */
export function RightRail(props: Props) {
  const { tab, onTab } = props;
  return (
    <div className={`dock dock-right ${props.className ?? ""}`} onMouseEnter={() => props.onHoverChange(true)} onMouseLeave={() => props.onHoverChange(false)}>
      <aside className="dock-panel right glass" aria-label="状态与回馈" aria-hidden={!props.className?.includes("is-open")}>
        <div className="right-body">
          {tab === "status" && (
            <StatusStrip
              config={props.config}
              voice={props.voice}
              useWeb={props.useWeb}
              serverOnline={props.serverOnline}
              emotionLabel={props.emotionLabel}
              lookName={props.lookName}
              speaking={props.speaking}
              canSpeak={props.canSpeak}
              onToggleWeb={props.onToggleWeb}
              onSpeak={props.onSpeak}
            />
          )}
          {tab === "feedback" && <FeedbackForm />}
          {tab === "probe" && <ProbeList autoRun />}
        </div>
        <div className="side-foot right-foot" role="tablist" aria-label="读数 回馈 测试">
          {(
            [
              { id: "status", label: "读数" },
              { id: "feedback", label: "回馈" },
              { id: "probe", label: "测试" },
            ] as const
          ).map((t) => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={tab === t.id ? "is-active" : ""} onClick={() => onTab(t.id as "status" | "feedback" | "probe")}>
              {t.label}
            </button>
          ))}
        </div>
      </aside>

      <button
        type="button"
        className="dock-grip"
        onClick={props.onTogglePin}
        aria-expanded={props.pinned}
        aria-label={props.pinned ? "收起右侧栏" : "展开右侧栏"}
        title="读数 · 回馈 · 测试（悬停或点击展开）"
      >
        {props.pinned ? <ChevronRight size={16} /> : <Gauge size={16} />}
        <span>态</span>
      </button>
    </div>
  );
}

/** 左栏面板里用到的页签类型（只是复用 DrawerTab，避免从 window-model 引入多余东西）。 */
export type { DrawerTab };
