import { useRef, useState } from "react";
import gsap from "gsap";
import { useGSAP } from "@gsap/react";

/** Short percentage counter shown once on first load; skipped under reduced motion. */
export default function Loader() {
  const [done, setDone] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const root = useRef<HTMLDivElement>(null);
  const count = useRef<HTMLSpanElement>(null);

  useGSAP(() => {
    if (done) return;
    const v = { n: 0 };
    gsap.timeline({ onComplete: () => setDone(true) })
      .to(v, { n: 100, duration: 0.9, ease: "power2.inOut", onUpdate: () => { count.current!.textContent = String(Math.round(v.n)).padStart(3, "0") + "%"; } })
      .to(root.current, { autoAlpha: 0, duration: 0.45, ease: "power1.out" });
  }, []);

  if (done) return null;
  return (
    <div className="loader" ref={root} aria-hidden="true">
      <span className="loader-mark">ComputeShield</span>
      <span className="loader-count" ref={count}>000%</span>
    </div>
  );
}
