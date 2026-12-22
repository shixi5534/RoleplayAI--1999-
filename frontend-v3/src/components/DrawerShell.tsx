import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { useFocusTrap } from "../lib/use-focus-trap";

interface Props {
  eyebrow: string;
  title: string;
  subtitle?: string;
  icon: ReactNode;
  size?: "md" | "lg" | "xl";
  onClose: () => void;
  /**
   * 用户发起的关闭（Esc / 点遮罩 / 关闭按钮）先经过它；省略时直接走 `onClose`。
   * 给带表单的抽屉做「有未保存修改先确认」用。
   */
  onRequestClose?: () => void;
  children: ReactNode;
  headerExtra?: ReactNode;
}

export function DrawerShell({
  eyebrow,
  title,
  subtitle,
  icon,
  size = "lg",
  onClose,
  onRequestClose,
  children,
  headerExtra,
}: Props) {
  const panelRef = useRef<HTMLElement>(null);
  const titleId = useId();
  // 用 ref 间接调用 onClose：父组件每次渲染传入新函数时，不会重新注册监听、
  // 也不会让焦点陷阱反复「卸载→恢复→再捕获」。
  const requestClose = onRequestClose ?? onClose;
  const requestCloseRef = useRef(requestClose);
  requestCloseRef.current = requestClose;

  // 抽屉打开即激活：把焦点移入面板并循环 Tab；关闭/卸载时把焦点还给触发元素。
  useFocusTrap(true, panelRef);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // 中文输入法也靠 Esc 收起候选框：组词期间的 Esc 是给输入法的，不能顺手关掉
      // 抽屉——否则正在编辑的长文会整稿丢失。
      if (event.isComposing) return;
      // 抽屉之上还有确认框（alertdialog）时，Esc 交给那一层处理，不把抽屉一起关掉。
      const topAlert = document.querySelector('[role="alertdialog"]');
      const panel = panelRef.current;
      if (topAlert && (!panel || !panel.contains(topAlert))) return;
      requestCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  return (
    <div
      className="drawer-backdrop"
      role="presentation"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <section
        ref={panelRef}
        className={`drawer-panel drawer-${size}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <header className="drawer-header">
          <span className="drawer-icon" aria-hidden="true">
            {icon}
          </span>
          <div className="drawer-title">
            <span className="eyebrow">{eyebrow}</span>
            <h2 id={titleId}>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <div className="drawer-header-extra">{headerExtra}</div>
          <button type="button" className="drawer-close" onClick={requestClose} aria-label="关闭面板">
            <X size={19} />
          </button>
        </header>
        <div className="drawer-body">{children}</div>
      </section>
    </div>
  );
}
