import { selectAutoTts, selectCurrentReply, selectPlaying, selectVoiceError, selectVoiceSpeed, selectVoiceVolume } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";
import { Icon } from "../ui/Icon";

export function VoiceDrawer() {
  const autoTts = useAppStore(selectAutoTts);
  const playing = useAppStore(selectPlaying);
  const volume = useAppStore(selectVoiceVolume);
  const speed = useAppStore(selectVoiceSpeed);
  const error = useAppStore(selectVoiceError);
  const reply = useAppStore(selectCurrentReply);
  const actions = useAppStore.getState();
  return (
    <section className="panel-section">
      <div className="panel-intro"><p>语音输入与朗读复用现有服务。语音异常时会给出提示，不会打断文字聊天。</p></div>
      <label className="setting-row"><span><strong>自动朗读回复</strong><small>每轮回复结束后调用 TTS</small></span><input type="checkbox" checked={autoTts} onChange={(event) => actions.setAutoTts(event.target.checked)} /></label>
      <label className="range-setting"><span>朗读音量 <strong>{volume}%</strong></span><input type="range" min="0" max="100" value={volume} onChange={(event) => actions.setVolume(Number(event.target.value))} /></label>
      <label className="range-setting"><span>朗读速度 <strong>{speed.toFixed(1)}×</strong></span><input type="range" min="0.5" max="2" step="0.1" value={speed} onChange={(event) => actions.setVoiceSpeed(Number(event.target.value))} /></label>
      <button type="button" className="primary-button" onClick={() => playing ? actions.stopSpeaking() : void actions.speak(reply)}><Icon name={playing ? "stop" : "play"} size={18} />{playing ? "停止播放" : "试听当前回复"}</button>
      {error && <p className="inline-error" role="alert">{error}</p>}
      <p className="panel-note">环境音素材将由你提供；当前版本不加载任何外部音频。</p>
    </section>
  );
}
