import { useEffect, useState } from "react";
import type { LLMConfig, VoiceCapabilities } from "../types";

interface StatusProps {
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
}

/** 右栏顶部的一小块读数：模型 / 语音 / 联网 / 服务 / 此刻。只有「联网」和「朗读」可点。 */
export function StatusStrip({ config, voice, useWeb, serverOnline, emotionLabel, lookName, speaking, canSpeak, onToggleWeb, onSpeak }: StatusProps) {
  const engine = voice?.runtime?.engine ?? "—";
  const lang = voice?.runtime?.language ?? "";
  const langText = lang === "zh" ? "中文" : lang === "en" ? "EN" : lang || "—";
  return (
    <div className="stat">
      <dl>
        <div>
          <dt>模型</dt>
          <dd title={config?.model ?? ""}>{config?.model ?? "…"}</dd>
        </div>
        <div>
          <dt>语音</dt>
          <dd>
            {langText} · {engine === "audio8" ? "Audio8" : engine === "edge" ? "Edge" : engine}
          </dd>
        </div>
        <div>
          <dt>联网</dt>
          <dd>
            <button type="button" className={`status-toggle ${useWeb ? "is-on" : ""}`} onClick={onToggleWeb} aria-pressed={useWeb}>
              {useWeb ? "开" : "关"}
            </button>
          </dd>
        </div>
        <div>
          <dt>服务</dt>
          <dd className={serverOnline ? "is-good" : "is-bad"}>{serverOnline ? "在线" : "离线"}</dd>
        </div>
      </dl>
      <div className="stat-now">
        <span>此刻</span>
        <b>
          {emotionLabel} · {lookName}
        </b>
        <button type="button" className="pill-btn" onClick={onSpeak} disabled={!canSpeak}>
          {speaking ? "停下" : "朗读"}
        </button>
      </div>
    </div>
  );
}

/* ───────────── 回馈（只存本机） ───────────── */

export interface FeedbackEntry {
  at: number;
  rating: number;
  note: string;
}

const FEEDBACK_KEY = "f4.feedback.v1";

function loadFeedback(): FeedbackEntry[] {
  try {
    const raw = localStorage.getItem(FEEDBACK_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? (parsed as FeedbackEntry[]) : [];
  } catch {
    return [];
  }
}

export function FeedbackForm() {
  const [rating, setRating] = useState(0);
  const [note, setNote] = useState("");
  const [count, setCount] = useState(() => loadFeedback().length);
  const [msg, setMsg] = useState("");

  const submit = () => {
    if (!rating && !note.trim()) {
      setMsg("先点一下或写一句。");
      return;
    }
    const next = [{ at: Date.now(), rating, note: note.trim() }, ...loadFeedback()].slice(0, 30);
    try {
      localStorage.setItem(FEEDBACK_KEY, JSON.stringify(next));
    } catch {
      /* ignore */
    }
    setCount(next.length);
    setRating(0);
    setNote("");
    setMsg(`已记下 · 共 ${next.length} 条`);
  };

  return (
    <div className="fb">
      <p>最近一条回复：</p>
      <div className="fb-row">
        {["很差", "一般", "还行", "不错", "很好"].map((label, i) => (
          <button
            key={label}
            type="button"
            className={rating === i + 1 ? "is-on" : ""}
            aria-pressed={rating === i + 1}
            onClick={() => setRating(i + 1)}
          >
            {label}
          </button>
        ))}
      </div>
      <textarea rows={2} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} placeholder="或者写一句…" aria-label="回馈备注" />
      <div className="fb-foot">
        <button type="button" className="fb-save" onClick={submit}>
          存下
        </button>
        <span aria-live="polite">{msg || (count ? `已有 ${count} 条` : "")}</span>
      </div>
    </div>
  );
}

/* ───────────── 测试（只读探针） ───────────── */

export interface ProbeRow {
  key: string;
  label: string;
  ok: boolean | null;
  ms?: number;
  detail?: string;
}

const PROBES: Array<{ key: string; label: string; url: string; describe: (json: any) => string }> = [
  { key: "health", label: "/health", url: "/health", describe: (j) => String(j?.status ?? "") },
  { key: "characters", label: "角色", url: "/api/characters", describe: (j) => j?.active_id ?? "" },
  { key: "llm", label: "模型", url: "/api/llm/config", describe: (j) => `${j?.provider ?? ""}` },
  { key: "knowledge", label: "记忆", url: "/api/knowledge/channels", describe: (j) => `${(j?.active ?? []).length} 路` },
  { key: "voice", label: "语音", url: "/voice/capabilities", describe: (j) => `${j?.runtime?.engine ?? ""}` },
];

async function runProbes(): Promise<ProbeRow[]> {
  return Promise.all(
    PROBES.map(async (probe): Promise<ProbeRow> => {
      const started = performance.now();
      try {
        const response = await fetch(probe.url, { cache: "no-store" });
        const ms = Math.round(performance.now() - started);
        if (!response.ok) return { key: probe.key, label: probe.label, ok: false, ms, detail: `HTTP ${response.status}` };
        const json = await response.json().catch(() => null);
        return { key: probe.key, label: probe.label, ok: true, ms, detail: probe.describe(json) };
      } catch {
        return { key: probe.key, label: probe.label, ok: false, ms: Math.round(performance.now() - started), detail: "失败" };
      }
    }),
  );
}

export function ProbeList({ autoRun }: { autoRun: boolean }) {
  const [rows, setRows] = useState<ProbeRow[]>([]);
  const [busy, setBusy] = useState(false);

  const go = async () => {
    setBusy(true);
    try {
      setRows(await runProbes());
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (autoRun && rows.length === 0 && !busy) void go();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRun]);

  return (
    <div className="probe">
      {rows.map((row) => (
        <div key={row.key} className={`probe-row ${row.ok ? "is-ok" : "is-fail"}`}>
          <span>{row.label}</span>
          <b>{row.ok ? "OK" : "×"}</b>
          <small>
            {row.ms}ms{row.detail ? ` · ${row.detail}` : ""}
          </small>
        </div>
      ))}
      <button type="button" className="txt" onClick={() => void go()} disabled={busy}>
        {busy ? "探测中…" : "重新测一次"}
      </button>
    </div>
  );
}
