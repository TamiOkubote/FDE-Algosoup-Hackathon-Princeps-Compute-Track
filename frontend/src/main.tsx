import { createRoot } from "react-dom/client";
import Lenis from "lenis";
import "lenis/dist/lenis.css";
import "@fontsource-variable/inter";
import App from "./App";
import "./styles.css";

if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
  // Nested scrollers (the offers list) keep their own wheel handling.
  new Lenis({ autoRaf: true, prevent: (node) => node.classList.contains("offers") });
}

createRoot(document.getElementById("root")!).render(<App />);
