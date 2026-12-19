import "./styles.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { getTheme } from "./util";

document.documentElement.dataset.theme = getTheme();     // before the first paint: no flash of the other theme

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
