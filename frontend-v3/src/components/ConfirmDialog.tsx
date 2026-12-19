import { useEffect, useId, useRef } from "react";
import { AlertTriangle, X } from "lucide-react";
import { useFocusTrap } from "../lib/use-focus-trap";

interface Props {
  title: string;
  message: string;
  label: string;
  tone?: "danger" | "normal";
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * 受控确认对话框（WAI-ARIA APG alertdialog 模式）。
 *
 * 由父组件按 `{confirmDialog && <ConfirmDialog ... />}` 挂载/卸载：
 * - 挂载时记录触发元素，把焦点移入卡片并聚焦确认按钮（`.confirm-actions` 的第二个按钮）；
 * - Tab / Shift+Tab 在卡片内循环（useFocusTrap）；
 * - Escape / 点击遮罩 / 「先不要」/ 关闭按钮 → onCancel；
 * - 卸载时由 useFocusTrap 自动把焦点恢复到触发元素。
 *
 * DOM 结构与 class 与 App.tsx 里原有的 .confirm-layer/.confirm-card 完全一致，
 * 只把 aria-label 换成 aria-labelledby（h3）/ aria-describedby（p）。
 */
export function ConfirmDialog({
  title,
  message,
  label,
  tone = "normal",
  onCancel,
  onConfirm,
}: Props) {
  const cardRef = useRef<HTMLElement>(null);
  const confirmButtonRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const messageId = useId();
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;

  useFocusTrap(true, cardRef);

  // 焦点陷阱默认落在第一个可聚焦元素（这里是「先不要」）；alertdialog 要求把
  // 初始焦点放在确认动作上，这里显式纠正（在陷阱 effect 之后执行）。
  useEffect(() => {
    confirmButtonRef.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCancelRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const danger = tone === "danger";

  return (
    <div
      className="confirm-layer"
      role="presentation"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <section
        ref={cardRef}
        className="confirm-card"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={messageId}
        tabIndex={-1}
      >
        <span className={`confirm-icon ${danger ? "is-danger" : ""}`}>
          <AlertTriangle size={21} />
        </span>
        <h3 id={titleId}>{title}</h3>
        <p id={messageId}>{message}</p>
        <div className="confirm-actions">
          <button type="button" className="btn-ghost" onClick={onCancel}>
            先不要
          </button>
          <button
            ref={confirmButtonRef}
            type="button"
            className={danger ? "btn-danger-solid" : "btn-primary"}
            onClick={onConfirm}
          >
            {label}
          </button>
        </div>
        <button type="button" className="confirm-close" onClick={onCancel} aria-label="关闭确认框">
          <X size={16} />
        </button>
      </section>
    </div>
  );
}
