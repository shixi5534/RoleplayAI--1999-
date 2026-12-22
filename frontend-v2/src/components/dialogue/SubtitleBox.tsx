import { selectCurrentReply, selectFollowUps, selectHistory, selectSessionError, selectSessionStatus } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";
import { Icon } from "../ui/Icon";

export function SubtitleBox() {
  const reply = useAppStore(selectCurrentReply);
  const followUps = useAppStore(selectFollowUps);
  const history = useAppStore(selectHistory);
  const status = useAppStore(selectSessionStatus);
  const error = useAppStore(selectSessionError);
  const send = useAppStore((state) => state.send);
  const retry = useAppStore((state) => state.retry);
  const busy = status === "preparing" || status === "streaming";
  const latestUser = [...history].reverse().find((message) => message.role === "user");
  // 中文排版靠字距拉开节奏（0.055em），但同样的字距会把英文缩写拆开：
  // "don't" 会渲染成 "don' t"，因为 letter-spacing 在撇号两侧都加了空隙。
  // 英文正文本身有词间空格分隔，不需要额外字距，所以按内容语种切换字距。
  // 判据：含 CJK 字符 → 中文排版；否则按拉丁文排版（字距归零）。
  const isCjk = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(reply);
  return (
    <section className="dialogue-layer" aria-label="角色对话">
      <div className="speaker-label"><span className="speaker-line" aria-hidden="true" /><span>MS. STRANGER</span><small>无名者</small></div>
      {latestUser && <div className="user-record"><span>你的记录</span><p>{latestUser.content}</p></div>}
      <div className={`subtitle-box${busy ? " is-speaking" : ""}`}>
        <span className="subtitle-notch" aria-hidden="true" />
        <p className={`subtitle-text${isCjk ? "" : " is-latin"}`} aria-live="polite" aria-atomic="false">{reply || "……"}{busy && <span className="stream-caret" aria-hidden="true" />}</p>
        {error && <div className="dialogue-error" role="alert"><span>{error}</span><button type="button" onClick={() => void retry()}><Icon name="history" size={16} />重试</button></div>}
      </div>
      {!!followUps.length && !busy && (
        <div className="follow-up-rail" aria-label="建议追问">
          <span>继续记录</span>
          {followUps.map((followUp) => <button type="button" key={followUp} onClick={() => void send(followUp)}>{followUp}<Icon name="chevron" size={14} /></button>)}
        </div>
      )}
    </section>
  );
}
