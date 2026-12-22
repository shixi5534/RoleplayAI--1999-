import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/manrope/index.css";
import "@fontsource/cormorant-garamond/latin-500.css";
import "@fontsource/cormorant-garamond/latin-600.css";
import "@fontsource/cormorant-garamond/latin-500-italic.css";
import "./styles/base.css";
import "./styles/shell.css";
import "./styles/stage.css";
import "./styles/chat.css";
import "./styles/drawers.css";
import "./styles/responsive.css";
import "./styles/theme-1999.css";
import "./styles/looks.css";
import "./styles/polish.css";
import App from "./App";
import { AppCrashScreen, ErrorBoundary } from "./components/ErrorBoundary";

// 根边界：任何渲染异常都降级为一张可恢复的回退页，而不是整页白屏。
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary fallback={AppCrashScreen}>
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
