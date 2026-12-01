import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles/tokens.css";
import "./styles/reset.css";
import "./styles/game-shell.css";
import "./styles/hud.css";
import "./styles/dialogue.css";

createRoot(document.getElementById("root")!).render(<App />);
