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

// Keyboard focus must not land under the sticky bar. Native focus scrolling is unreliable while Lenis is animating, so place it explicitly.
document.addEventListener("focusin", (e) => {
  const el = e.target as HTMLElement, bar = document.querySelector<HTMLElement>(".topbar");
  if (!bar || bar.contains(el) || !el.matches(":focus-visible")) return;
  const r = el.getBoundingClientRect(), limit = bar.offsetHeight + 8;
  if (r.top < limit) jumpTo(window.scrollY + r.top - limit - 40);
});
