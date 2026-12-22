import { useEffect, useRef } from "react";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  busy: boolean;
  placeholder: string;
}

/** 一条线、一个字：Enter 送出，Shift+Enter 换行，生成中用「停下」。 */
export function Composer({ value, onChange, onSend, onStop, busy, placeholder }: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    node.style.height = "0px";
    node.style.height = `${Math.min(120, Math.max(26, node.scrollHeight))}px`;
  }, [value]);

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (!busy) onSend();
      }}
    >
      <textarea
        ref={ref}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            if (!busy) onSend();
          }
        }}
        rows={1}
        maxLength={4000}
        placeholder={placeholder}
        aria-label="输入消息"
      />
      {busy ? (
        <button type="button" className="composer-act is-stop" onClick={onStop}>
          停下
        </button>
      ) : (
        <button type="submit" className="composer-act" disabled={!value.trim()}>
          送出
        </button>
      )}
    </form>
  );
}
