import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";

interface Props {
  /** Rendered instead of the crashed subtree. `reset` clears the error and remounts the children. */
  fallback: (error: Error, reset: () => void) => ReactNode;
  /** Changing this key clears a shown error, e.g. when the user asks to try again. */
  resetKey?: unknown;
  children: ReactNode;
}

interface State {
  error: Error | null;
}

/**
 * React 错误边界：把渲染异常与懒加载 chunk 失败限制在子树里，而不是卸载整棵树。
 *
 * 2026-12-19 之前全站没有任何边界——任何渲染异常、或发版后旧页面点导航触发
 * `import()` 404，用户看到的都是白屏。
 *
 * 只捕获渲染期的错误；事件处理与异步代码里的异常需要调用方自己 try/catch。
 * 注意 `React.lazy` 的 chunk 一旦加载失败，其 Promise 会保持 rejected，`reset`
 * 对它无效——那种情况只能重新加载页面（见 AppCrashScreen / DrawerCrashScreen）。
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // 栈只进控制台：回退界面故意不向访客展示技术细节。
    console.error("[Lunaria] 渲染出错，已降级显示：", error, info.componentStack);
  }

  componentDidUpdate(prevProps: Props): void {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  render(): ReactNode {
    const { error } = this.state;
    if (error) return this.props.fallback(error, () => this.setState({ error: null }));
    return this.props.children;
  }
}

/** 根边界的回退：整个应用都渲染不出来时，唯一可靠的出路是重新加载。 */
export function AppCrashScreen(): ReactNode {
  return (
    <div className="app-crash" role="alert">
      <AlertTriangle size={28} aria-hidden="true" />
      <h1>沙龙的灯闪了一下</h1>
      <p>界面遇到了一个没预料到的情况。你的对话记录保存在这个浏览器里，重新加载后还在。</p>
      <button type="button" className="btn-primary" onClick={() => window.location.reload()}>
        重新加载
      </button>
    </div>
  );
}

/** 抽屉边界的回退：面板打不开时，对话区必须还能用。 */
export function DrawerCrashScreen({ onRetry, onClose }: { onRetry: () => void; onClose: () => void }): ReactNode {
  return (
    <div className="drawer-backdrop" role="presentation" onPointerDown={(event) => event.stopPropagation()}>
      <section className="drawer-crash" role="alertdialog" aria-modal="true" aria-labelledby="drawer-crash-title">
        <AlertTriangle size={22} aria-hidden="true" />
        <h2 id="drawer-crash-title">这个面板没能打开</h2>
        <p>可能是刚更新过版本，也可能是面板里的内容出了问题。对话区不受影响。</p>
        <div className="drawer-crash-actions">
          <button type="button" className="btn-ghost" onClick={onClose}>
            回到对话
          </button>
          <button type="button" className="btn-soft" onClick={onRetry}>
            再试一次
          </button>
          <button type="button" className="btn-primary" onClick={() => window.location.reload()}>
            重新加载页面
          </button>
        </div>
      </section>
    </div>
  );
}
