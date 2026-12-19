import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";

export interface ToastItem {
  id: string;
  message: string;
  tone: "info" | "success" | "error";
}

export function ToastHost({
  toasts,
  onDismiss,
}: {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}) {
  return (
    <div className="toast-host" aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => {
        const Icon = toast.tone === "success" ? CheckCircle2 : toast.tone === "error" ? AlertCircle : Info;
        return (
          <div key={toast.id} className={`toast toast-${toast.tone}`} role="status">
            <Icon size={17} aria-hidden="true" />
            <span>{toast.message}</span>
            <button type="button" className="toast-close" onClick={() => onDismiss(toast.id)} aria-label="关闭提示">
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
