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
  return (
    <section className="dialogue-layer" aria-label="角色对话">
      <div className="speaker-label"><span className="speaker-line" aria-hidden="true" /><span>MS. STRANGER</span><small>无名者</small></div>
      {latestUser && <div className="user-record"><span>你的记录</span><p>{latestUser.content}</p></div>}
      <div className={`subtitle-box${busy ? " is-speaking" : ""}`}>
        <span className="subtitle-notch" aria-hidden="true" />
        <p className="subtitle-text" aria-live="polite" aria-atomic="false">{reply || "……"}{busy && <span className="stream-caret" aria-hidden="true" />}</p>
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
