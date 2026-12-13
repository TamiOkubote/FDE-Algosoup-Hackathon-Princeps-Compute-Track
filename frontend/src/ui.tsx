import type { ReactNode } from "react";
import SpotlightCard from "./reactbits/SpotlightCard";

export const usd = (v: number, d = 0) => (v < 0 ? "−$" : "$") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
export const signed = (v: number) => (v >= 0 ? "+" : "−") + usd(Math.abs(v));
export const pct = (v: number, d = 3) => (v * 100).toFixed(d) + "%";
export const num = (v: number, d = 0) => v.toLocaleString("en-US", { maximumFractionDigits: d });

export const C = { float: "#bf8276", swap: "#ff5a2b", cap: "#f5c26b", budget: "#f2e3e0", grid: "rgba(242,227,224,0.09)" };
const GLOW: Record<string, string> = { public: "#f2e3e0", assumption: "#f5c26b", simulated: "#ff5a2b" };

export function Card({ kind = "", children }: { kind?: string; children: ReactNode }) {
  return (
    <SpotlightCard className={`card ${kind}`} spotlightColor={GLOW[kind.split(" ")[0]] ?? "#ecc0b7"} spotlightSize={320} intensity={0.1} borderGlow={0.5}>
      {children}
    </SpotlightCard>
  );
}

export function Tag({ kind }: { kind: "public" | "assumption" | "simulated" }) {
  const label = { public: "Public data", assumption: "Assumption", simulated: "Simulated" }[kind];
  return <span className={`tag tag-${kind}`}>{label}</span>;
}

export function Field({ label, value, onChange, step = 1, min, max, prefix, suffix }: {
  label: string; value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number; prefix?: string; suffix?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <div className="field-box">
        {prefix && <em>{prefix}</em>}
        <input type="number" value={Number.isFinite(value) ? value : ""} step={step} min={min} max={max}
          onChange={(e) => onChange(e.target.valueAsNumber)} />
        {suffix && <em>{suffix}</em>}
      </div>
    </label>
  );
}
