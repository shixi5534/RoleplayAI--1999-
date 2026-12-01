import { selectHistory } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";
import { Icon } from "../ui/Icon";

export function HistoryDrawer() {
  const history = useAppStore(selectHistory);
  const clear = useAppStore((state) => state.clear);
  const setActivePanel = useAppStore((state) => state.setActivePanel);
  return (
    <section className="panel-section">
      <div className="panel-intro"><p>这里保存本轮会话的记录。会话真相由后端维护，刷新后可恢复。</p><button type="button" className="text-button danger" disabled={!history.length} onClick={() => { if (window.confirm("确认清空本次会话记忆？")) void clear(); }}><Icon name="trash" size={16} />清空记忆</button></div>
      {!history.length ? <div className="empty-state"><Icon name="book" size={32} /><h3>档案尚未落笔</h3><p>发送第一条消息后，记录会出现在这里。</p></div> : (
        <ol className="history-list">{history.map((message, index) => <li key={`${index}-${message.role}`} className={`history-item is-${message.role}`}><span>{message.role === "user" ? "你" : "无名者"} · {String(index + 1).padStart(2, "0")}</span><p>{message.content}</p></li>)}</ol>
      )}
      <button type="button" className="primary-button" onClick={() => setActivePanel(null)}>返回对话</button>
    </section>
  );
}
