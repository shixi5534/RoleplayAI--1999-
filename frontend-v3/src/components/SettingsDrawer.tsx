import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronRight,
  CloudDownload,
  Coffee,
  Database,
  Download,
  ExternalLink,
  Feather,
  Flame,
  Gauge,
  Globe2,
  HardDrive,
  Heart,
  Info,
  MonitorUp,
  MoonStar,
  RotateCcw,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wind,
} from "lucide-react";
import type { Preferences } from "../types";
import { api } from "../lib/api";
import { DrawerShell } from "./DrawerShell";

interface Props {
  preferences: Preferences;
  onPreferencesChange: (next: Preferences) => void;
  serverOnline: boolean;
  onExportAll: () => void;
  onClearLocalData: () => void;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
  onClose: () => void;
}

function temperatureWord(value: number): string {
  if (value <= 0.35) return "克制 · 像一封严谨的信";
  if (value <= 0.7) return "沉静 · 留有余地";
  if (value <= 1.0) return "灵动 · 恰好的温度";
  if (value <= 1.3) return "自由 · 多一点意外";
  return "恣意 · 像一场即兴的梦";
}

export function SettingsDrawer({
  preferences,
  onPreferencesChange,
  serverOnline,
  onExportAll,
  onClearLocalData,
  onNotify,
  onClose,
}: Props) {
  const [launching, setLaunching] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    },
    [],
  );

  const patch = (next: Partial<Preferences>) => onPreferencesChange({ ...preferences, ...next });

  const launchDesktopPet = async () => {
    if (launching) return;
    setLaunching(true);
    try {
      const result = await api<{ ok: boolean; already_running?: boolean; launched?: boolean }>(
        "/api/desktop-pet/launch",
        { method: "POST" },
      );
      onNotify(
        result.already_running ? "桌面伴侣已经在桌面上散步了" : "桌面伴侣已出发，请看看桌面右下角",
        "success",
      );
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "唤起桌面伴侣失败", "error");
    } finally {
      setLaunching(false);
    }
  };

  const resetLocal = () => {
    if (!confirmReset) {
      setConfirmReset(true);
      // The "click again to confirm" state must expire on its own so a stray
      // click minutes later cannot wipe local data without a fresh warning.
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
      resetTimerRef.current = setTimeout(() => {
        resetTimerRef.current = null;
        setConfirmReset(false);
      }, 5000);
      return;
    }
    if (resetTimerRef.current) {
      clearTimeout(resetTimerRef.current);
      resetTimerRef.current = null;
    }
    onClearLocalData();
    setConfirmReset(false);
    onNotify("本地对话与浏览器模型配置已清空；服务端角色与知识库未受影响", "success");
  };

  return (
    <DrawerShell
      eyebrow="PREFERENCES · 偏好设置"
      title="把夜晚调成你喜欢的样子"
      subtitle="这些偏好只保存在这个浏览器里，随时可以改回来。"
      icon={<Settings2 size={22} />}
      size="lg"
      onClose={onClose}
    >
      <div className="settings-stack">
        <section className="settings-section">
          <div className="settings-section-title">
            <span className="settings-icon">
              <Feather size={18} />
            </span>
            <div>
              <h3>她说话的方式</h3>
              <p>调整思考的温度：越低越沉稳，越高越有想象力。从下一句开始生效。</p>
            </div>
            <button
              type="button"
              className="btn-ghost btn-sm"
              onClick={() => patch({ temperature: 0.8 })}
              disabled={preferences.temperature === 0.8}
            >
              <RotateCcw size={13} /> 恢复默认
            </button>
          </div>
          <div className="temperature-card">
            <div className="temperature-heading">
              <div>
                <small>CREATIVITY</small>
                <strong>{preferences.temperature.toFixed(2)}</strong>
              </div>
              <span className="temperature-word">{temperatureWord(preferences.temperature)}</span>
            </div>
            <div className="temperature-range-wrap">
              <input
                type="range"
                min="0"
                max="1.5"
                step="0.05"
                value={preferences.temperature}
                onChange={(event) => patch({ temperature: Number(event.target.value) })}
                aria-label="回复创意温度"
                style={{ "--progress": `${(preferences.temperature / 1.5) * 100}%` } as React.CSSProperties}
              />
              <div className="temperature-marks" aria-hidden="true">
                <span>0.0 严谨</span>
                <span>0.8 恰好</span>
                <span>1.5 恣意</span>
              </div>
            </div>
          </div>
        </section>

        <section className="settings-section">
          <div className="settings-section-title">
            <span className="settings-icon">
              <Wind size={18} />
            </span>
            <div>
              <h3>舞台的呼吸</h3>
              <p>星光、动态与联网偏好。它们只影响观感，不会改变角色记忆。</p>
            </div>
          </div>
          <div className="preference-list settings-preference-list">
            <div className="preference-row">
              <span className="preference-icon">
                <Sparkles size={17} />
              </span>
              <div className="preference-copy">
                <b>星尘与漂浮微光</b>
                <small>舞台上的星点呼吸与慢速漂浮的光尘；关闭后画面更安静。</small>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={preferences.ambient}
                className={`toggle-switch ${preferences.ambient ? "is-on" : ""}`}
                onClick={() => patch({ ambient: !preferences.ambient })}
                aria-label="星尘与漂浮微光"
              >
                <i />
              </button>
            </div>
            <div className="preference-row">
              <span className="preference-icon">
                <Wind size={17} />
              </span>
              <div className="preference-copy">
                <b>减少动态效果</b>
                <small>暂停闪烁、漂浮和过渡动画，适合容易晕动或喜欢静谧的你。</small>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={preferences.reduceMotion}
                className={`toggle-switch ${preferences.reduceMotion ? "is-on" : ""}`}
                onClick={() => patch({ reduceMotion: !preferences.reduceMotion })}
                aria-label="减少动态效果"
              >
                <i />
              </button>
            </div>
            <div className="preference-row">
              <span className="preference-icon">
                <Globe2 size={17} />
              </span>
              <div className="preference-copy">
                <b>新对话默认开启联网</b>
                <small>每一轮都能先看看互联网再作答；也可以在输入框旁逐轮切换。</small>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={preferences.defaultWeb}
                className={`toggle-switch ${preferences.defaultWeb ? "is-on" : ""}`}
                onClick={() => patch({ defaultWeb: !preferences.defaultWeb })}
                aria-label="新对话默认开启联网"
              >
                <i />
              </button>
            </div>
          </div>
        </section>

        <section className="settings-section">
          <div className="settings-section-title">
            <span className="settings-icon">
              <HardDrive size={18} />
            </span>
            <div>
              <h3>本地数据与服务</h3>
              <p>对话记录自动保存在这个浏览器里；角色、书库与模型设置在服务端。</p>
            </div>
          </div>
          <div className="data-actions-grid">
            <button type="button" className="data-action-card" onClick={onExportAll}>
              <span>
                <Download size={19} />
              </span>
              <div>
                <b>导出全部对话</b>
                <small>把浏览器的全部夜谈记录存成一份 JSON 备份。</small>
              </div>
              <ChevronRight size={16} />
            </button>
            <button
              type="button"
              className={`data-action-card is-danger ${confirmReset ? "is-confirming" : ""}`}
              onClick={resetLocal}
            >
              <span>
                <Trash2 size={19} />
              </span>
              <div>
                <b>{confirmReset ? "再点一次确认清空" : "清空本地对话与配置"}</b>
                <small>{confirmReset ? "此操作不可撤销，但不会动服务端角色与书库。" : "只清空当前浏览器的记录，不会碰角色和知识库。"}</small>
              </div>
              <ChevronRight size={16} />
            </button>
          </div>
        </section>

        <section className="settings-section">
          <div className="settings-section-title">
            <span className="settings-icon">
              <MonitorUp size={18} />
            </span>
            <div>
              <h3>把陪伴带到桌面</h3>
              <p>悬浮的桌面伴侣会复用同一个角色大脑和声音，在桌面角落安静地陪着你。</p>
            </div>
            <button type="button" className="btn-primary btn-sm" onClick={() => void launchDesktopPet()} disabled={launching}>
              {launching ? "正在唤起…" : "唤起桌面伴侣"} <ExternalLink size={13} />
            </button>
          </div>
        </section>

        <section className="about-card">
          <div className="about-mark" aria-hidden="true">
            <MoonStar size={24} />
          </div>
          <div>
            <span className="eyebrow">LUNARIA · 夜航手记</span>
            <h3>为一场不慌不忙的对话而做</h3>
            <p>
              新前端 v3.0 · React + Live2D Cubism 4。夜蓝与鸢尾紫取自她的帽檐、裙摆与缎带，
              黄铜色来自沙龙的灯。愿这里的每一句回答，都像有人真的在听。
            </p>
          </div>
          <div className="about-status">
            <span className={`about-status-dot ${serverOnline ? "is-online" : ""}`} />
            <div>
              <b>{serverOnline ? "角色服务在线" : "角色服务离线"}</b>
              <small>{window.location.host}</small>
            </div>
          </div>
        </section>
      </div>
    </DrawerShell>
  );
}
