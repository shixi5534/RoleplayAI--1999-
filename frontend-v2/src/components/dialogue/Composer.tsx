import { useState } from "react";
import { selectDraft, selectPlaying, selectRecording, selectSessionStatus, selectUseWeb } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";
import { Icon } from "../ui/Icon";

export function Composer() {
  const draft = useAppStore(selectDraft);
  const useWeb = useAppStore(selectUseWeb);
  const status = useAppStore(selectSessionStatus);
  const recording = useAppStore(selectRecording);
  const playing = useAppStore(selectPlaying);
  const [focused, setFocused] = useState(false);
  const actions = useAppStore.getState();
  const busy = status === "preparing" || status === "streaming";
  const submit = () => { if (!busy && draft.trim()) void actions.send(); };
  return (
    <div className="composer-wrap">
      <div className={`composer${focused ? " is-focused" : ""}${recording ? " is-recording" : ""}`}>
        <button type="button" className={`composer-tool${useWeb ? " is-active" : ""}`} aria-pressed={useWeb} title="本轮联网检索" onClick={() => actions.setUseWeb(!useWeb)}><Icon name="web" /><span>{useWeb ? "联网开启" : "联网"}</span></button>
        <button type="button" className={`composer-tool${recording ? " is-active" : ""}`} aria-pressed={recording} title={recording ? "结束录音" : "语音输入"} onClick={() => recording ? actions.stopRecording() : void actions.startRecording()}><Icon name="mic" /><span>{recording ? "录音中" : "语音"}</span></button>
        <label className="composer-input">
          <span className="sr-only">输入消息</span>
          <textarea rows={1} value={draft} placeholder={recording ? "正在聆听…" : "写下想对无名者说的话…"} onChange={(event) => actions.setDraft(event.target.value)} onFocus={() => setFocused(true)} onBlur={() => setFocused(false)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); submit(); } }} />
        </label>
        {busy || playing ? (
          <button type="button" className="send-button stop-button" onClick={() => actions.stop()} aria-label={busy ? "停止生成" : "停止播放"}><Icon name="stop" /><span>{busy ? "停止" : "静音"}</span></button>
        ) : (
          <button type="button" className="send-button" onClick={submit} disabled={!draft.trim()} aria-label="发送消息"><Icon name="send" /><span>发送</span></button>
        )}
      </div>
      <div className="composer-meta"><span>ENTER 发送 · SHIFT + ENTER 换行</span><span>{draft.length} / 4000</span></div>
    </div>
  );
}
