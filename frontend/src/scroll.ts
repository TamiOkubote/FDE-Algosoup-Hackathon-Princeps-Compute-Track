import Lenis from "lenis";
import "lenis/dist/lenis.css";

// Sideways scrollers and the offers list keep native wheel handling (Shift-wheel, nested scroll).
const lenis = window.matchMedia("(prefers-reduced-motion: reduce)").matches
  ? null
  : new Lenis({ autoRaf: true, prevent: (node) => !!node.closest(".offers, .tabs, .scroll-x") });

export function jumpTo(y: number) {
  if (lenis) lenis.scrollTo(y, { immediate: true, force: true });
  else window.scrollTo(0, y);
}
