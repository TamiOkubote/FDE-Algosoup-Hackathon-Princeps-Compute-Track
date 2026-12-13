import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { gsap } from "gsap";
import { useGSAP } from "@gsap/react";
import Loader from "./Loader";
import { jumpTo } from "./scroll";
import AnimatedContent from "./reactbits/AnimatedContent";
import CountUp from "./reactbits/CountUp";
import DotGrid from "./reactbits/DotGrid";
import ShinyText from "./reactbits/ShinyText";
import SplitText from "./reactbits/SplitText";
import Plot from "./Plot";
import Labs, { TABS, type TabId } from "./Labs";
import { C, Card, Field, Tag, num, pct, signed, usd } from "./ui";
import { Analysis, Inputs, Ledger, Metrics, Snapshot, getLedger, getLedgerCsv, getSnapshot, runAnalysis } from "./api";

const DEFAULTS: Inputs = {
  gpu_count: 64, hours_per_month: 730, months: 12, budget_usd: 2_850_000, strike: 4.75, max_breach: 0.05,
  seeds: [42, 43], paths: 50_000, sigma: 0.35, basis: 0.10, demand: 0.10, cap_premium_per_hour: 0.25,
};

const utc = (s: string | null) => (s ? s.replace("T", " ").replace(/(\.\d+)?Z$/, " UTC") : "unknown");

function Reveal({ children }: { children: ReactNode }) {
  return <AnimatedContent className="section" distance={32} duration={0.7} threshold={0.05}>{children}</AnimatedContent>;
}

function Kpi({ label, to, decimals = 0, prefix = "", suffix = "", tone = "" }: { label: string; to: number; decimals?: number; prefix?: string; suffix?: string; tone?: string }) {
  return (
    <div className={`kpi ${tone}`}>
      <span>{label}</span>
      <b><CountUp to={to} decimals={decimals} prefix={prefix} suffix={suffix} separator="," duration={1.2} /></b>
    </div>
  );
}

function Slider({ label, value, onChange, min, max, step, base }: {
  label: string; value: number; onChange: (v: number) => void; min: number; max: number; step: number; base: number;
}) {
  return (
    <label className="slider">
      <span>{label} <b>{pct(value, 0)}</b>{value !== base && <i> base {pct(base, 0)}</i>}</span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(+e.target.value)} />
    </label>
  );
}

export default function App() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [snapError, setSnapError] = useState("");
  const [draft, setDraft] = useState<Inputs>(DEFAULTS);
  const [inputs, setInputs] = useState<Inputs>(DEFAULTS);
  const [result, setResult] = useState<Analysis | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [ratio, setRatio] = useState(95);
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [stressDraft, setStressDraft] = useState({ sigma: 0.35, demand: 0.25, basis: 0.10 });
  const [stress, setStress] = useState<Analysis | null>(null);
  const [stressBusy, setStressBusy] = useState(false);
  const [showOffers, setShowOffers] = useState(false);
  const [tab, setTab] = useState<TabId>("budget");
  // Plotly sizes hidden charts to zero; re-measure when the budget tab returns.
  useEffect(() => { if (tab === "budget") window.dispatchEvent(new Event("resize")); }, [tab]);

  const loadSnap = useCallback((refresh = false) => {
    setSnapError("");
    getSnapshot(refresh).then(setSnap).catch((e) => setSnapError(e.message));
  }, []);

  const run = useCallback(async (next: Inputs) => {
    setBusy(true); setError("");
    try {
      const res = await runAnalysis(next);
      setResult(res); setInputs(next); setRatio(res.display_ratio); setLedger(null); setStress(null);
      setStressDraft({ sigma: next.sigma, demand: Math.max(next.demand, 0.25), basis: next.basis });
    } catch (e: any) { setError(e.message); }
    setBusy(false);
  }, []);

  useEffect(() => { loadSnap(); run(DEFAULTS); }, [loadSnap, run]);

  const set = (k: keyof Inputs) => (v: number) => setDraft((d) => ({ ...d, [k]: v }));
  const dirty = JSON.stringify(draft) !== JSON.stringify(inputs);
  const seed0 = result ? String(result.resolved_inputs.seeds[0]) : "";
  const rows = result?.per_seed[seed0] ?? [];
  const floating = rows[0];
  const hedged = rows.find((r) => r.ratio === ratio);
  const cap = result?.cap[seed0];
  const planned = draft.gpu_count * draft.hours_per_month * draft.months;
  const quote = snap?.selected;
  const startPrice = draft.start_price ?? quote?.usd_per_gpu_hour;

  // Follow-up requests reuse the snapshot the analysis ran on, not whatever is newest now.
  const pinned = useMemo<Inputs>(() => ({ ...inputs, snapshot_id: result?.snapshot?.snapshot_id ?? null }), [inputs, result]);

  const openPath = useCallback((path: number) => {
    if (!result) return;
    getLedger(pinned, result.path_sample.seed, path, ratio / 100).then(setLedger).catch((e) => setError(e.message));
  }, [pinned, result, ratio]);

  useEffect(() => { if (ledger && Math.round(ledger.hedge_ratio * 100) !== ratio) openPath(ledger.path); }, [ratio]); // eslint-disable-line

  const exportCsv = async () => {
    if (!ledger) return;
    const text = await getLedgerCsv(pinned, ledger.seed, ledger.path, ledger.hedge_ratio);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = `ledger-seed${ledger.seed}-path${ledger.path}.csv`;
    a.click();
  };

  const runStress = async () => {
    setStressBusy(true); setError("");
    try { setStress(await runAnalysis({ ...pinned, ...stressDraft })); } catch (e: any) { setError(e.message); }
    setStressBusy(false);
  };

  const page = useRef<HTMLDivElement>(null);
  const motion = (run: () => void) => {
    const mm = gsap.matchMedia();
    mm.add("(prefers-reduced-motion: no-preference)", run);
    return () => mm.revert();
  };
  useGSAP(() => motion(() => {
    gsap.fromTo(".banner.verdict", { opacity: 0, y: -10, scale: 0.985 }, { opacity: 1, y: 0, scale: 1, duration: 0.5, ease: "power3.out" });
  }), { scope: page, dependencies: [result?.run_id] });
  useGSAP(() => motion(() => {
    gsap.fromTo(".swapcell", { opacity: 0.25, y: 5 }, { opacity: 1, y: 0, duration: 0.35, stagger: 0.03, ease: "power2.out", overwrite: true });
  }), { scope: page, dependencies: [ratio] });
  useGSAP(() => motion(() => {
    gsap.fromTo(".ledger tbody tr", { opacity: 0, x: -14 }, { opacity: 1, x: 0, duration: 0.35, stagger: 0.025, ease: "power2.out", overwrite: true });
  }), { scope: page, dependencies: [ledger?.path, ledger?.hedge_ratio] });
  useGSAP(() => motion(() => {
    gsap.fromTo(".stress tbody tr", { opacity: 0, y: 8 }, { opacity: 1, y: 0, duration: 0.4, stagger: 0.05, ease: "power2.out" });
  }), { scope: page, dependencies: [stress?.run_id] });

  const histogram = useMemo(() => {
    if (!result) return null;
    const h = result.histogram;
    const mids = h.edges.slice(0, -1).map((e, i) => (e + h.edges[i + 1]) / 2);
    const width = h.edges[1] - h.edges[0];
    const trace = (name: string, y: number[], color: string): Plotly.Data => ({
      type: "bar", x: mids, y, width, name, marker: { color }, opacity: 0.55,
      hovertemplate: "%{x:$,.0f}<br>%{y:,} paths<extra>" + name + "</extra>",
    });
    const budget = result.resolved_inputs.budget_usd;
    const top = Math.max(...h.swap[String(ratio)], ...h.swap["0"], ...h.cap);
    return {
      data: [trace("Floating", h.swap["0"], C.float), trace(`${ratio}% swap`, h.swap[String(ratio)], C.swap), trace("Full annual cap", h.cap, C.cap)],
      layout: {
        barmode: "overlay", bargap: 0,
        xaxis: { title: { text: "Annual cost, USD" }, tickformat: "$.2s", gridcolor: C.grid },
        yaxis: { title: { text: "Simulated years" }, gridcolor: C.grid },
        shapes: [{ type: "line", x0: budget, x1: budget, y0: 0, y1: top * 1.05, line: { color: C.budget, width: 2, dash: "dash" } }],
        annotations: [{ x: budget, y: top * 1.05, text: `Budget ${usd(budget)}`, showarrow: false, xanchor: "left", xshift: 6, font: { color: C.budget } }],
      } as Partial<Plotly.Layout>,
    };
  }, [result, ratio]);

  const breachCurve = useMemo(() => {
    if (!result) return null;
    const limit = result.resolved_inputs.max_breach;
    const data: Plotly.Data[] = Object.entries(result.per_seed).map(([seed, r], i) => ({
      type: "scatter", mode: "lines+markers", name: `Seed ${seed}`, x: r.map((m) => m.ratio as number), y: r.map((m) => m.breach_rate),
      line: { color: i ? "#bf8276" : C.swap, dash: i ? "dot" : "solid" }, marker: { size: 5 },
      customdata: r.map((m) => m.breaches), hovertemplate: "%{x}% hedged<br>%{y:.3%} over budget<br>%{customdata:,} paths<extra>Seed " + seed + "</extra>",
    }));
    return {
      data,
      layout: {
        xaxis: { title: { text: "Share of planned hours hedged" }, ticksuffix: "%", gridcolor: C.grid },
        yaxis: { title: { text: "Years over budget" }, tickformat: ".0%", rangemode: "tozero", gridcolor: C.grid },
        shapes: [
          { type: "line", x0: 0, x1: 100, y0: limit, y1: limit, line: { color: C.budget, width: 1.5, dash: "dash" } },
          { type: "line", x0: ratio, x1: ratio, y0: 0, y1: 1, yref: "paper", line: { color: "#f2e3e0", width: 1 } },
        ],
        annotations: [{ x: 0, y: limit, text: `${pct(limit, 0)} tolerance`, showarrow: false, xanchor: "left", yshift: 9, font: { color: C.budget } }],
      } as Partial<Plotly.Layout>,
    };
  }, [result, ratio]);

  const scatter = useMemo(() => {
    if (!result) return null;
    const q = result.planned_hours;
    const pts = result.path_sample.paths;
    const premium = result.cap[seed0].premium;
    const mk = (name: string, cost: (p: (typeof pts)[0]) => number, color: string): Plotly.Data => ({
      type: "scatter", mode: "markers", name, x: pts.map((p) => p.average_index), y: pts.map((p) => cost(p) / q),
      customdata: pts.map((p) => p.path), marker: { color, size: 5, opacity: 0.6 },
      hovertemplate: "Path %{customdata}<br>Average index $%{x:.2f}<br>Effective cost $%{y:.2f}/GPU-h<extra>" + name + "</extra>",
    });
    const b = result.resolved_inputs.budget_usd / q;
    return {
      data: [mk("Floating", (p) => p.invoice, C.float), mk(`${ratio}% swap`, (p) => p.invoice - (ratio / 100) * p.swap, C.swap),
        mk("Full annual cap", (p) => p.invoice - p.call + premium, C.cap)],
      layout: {
        xaxis: { title: { text: "Average index, USD per GPU-hour" }, tickprefix: "$", gridcolor: C.grid },
        yaxis: { title: { text: "Effective cost per planned GPU-hour" }, tickprefix: "$", gridcolor: C.grid },
        shapes: [{ type: "line", x0: 0, x1: 1, xref: "paper", y0: b, y1: b, line: { color: C.budget, width: 1.5, dash: "dash" } }],
        hovermode: "closest",
      } as Partial<Plotly.Layout>,
    };
  }, [result, ratio, seed0]);

  const column = (m: Metrics | undefined, premium: string) => m && [usd(m.mean_cost), usd(m.cvar95), `${pct(m.breach_rate)} (${num(m.breaches)} of ${num(inputs.paths)})`, premium];
  const metricLabels = ["Mean annual cost", "Worst 5% mean", "Over budget", "Upfront premium"];
  const cols = [column(floating, "$0"), column(hedged, "$0 assumed"), column(cap, cap ? usd(cap.premium) : "")];

  const content = useRef<HTMLElement>(null);
  // The tab row scrolls sideways on narrow screens; keep the focused or active tab fully inside it.
  const showTab = (e: { currentTarget: HTMLElement }) => {
    const b = e.currentTarget, nav = b.parentElement!;
    const left = b.offsetLeft - nav.offsetLeft;
    if (left < nav.scrollLeft) nav.scrollLeft = left;
    else if (left + b.offsetWidth > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = left + b.offsetWidth - nav.clientWidth;
  };
  // A view opened from further down the page starts at its first section, just under the sticky bar.
  const openTab = (id: typeof tab) => {
    setTab(id);
    const bar = document.querySelector(".topbar") as HTMLElement;
    const top = content.current!.getBoundingClientRect().top + window.scrollY - bar.offsetHeight;
    if (window.scrollY > top) jumpTo(top);
  };

  return (
    <div className="page" ref={page}>
      <Loader />
      <div className="topbar">
        <a className="brand" href="/" aria-label="ComputeShield" onClick={(e) => { e.preventDefault(); setTab("budget"); jumpTo(0); }}><i aria-hidden="true" />ComputeShield</a>
        <nav className="tabs" role="tablist" aria-label="Views">
          {TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "on" : ""} onClick={(e) => { showTab(e); openTab(t.id); }} onFocus={showTab}>{t.label}</button>)}
        </nav>
        <a className="cta" href="https://gpurentalprices.com/data" target="_blank" rel="noreferrer">Price data <span aria-hidden="true">↗</span></a>
      </div>

      <header>
        <div className="hero-bg" aria-hidden="true"><DotGrid dotSize={2} gap={24} baseColor="#3a1810" activeColor="#ff5a2b" proximity={130} glow={0.4} fade={0.6} clickShock={false} /></div>
        <p className="eyebrow"><ShinyText text="PRINCEPS × Algosoup · Challenge 2 · Research prototype" color="#ecc0b7" shineColor="#ffffff" speed={3} /></p>
        <SplitText tag="h1" text="ComputeShield" textAlign="center" trigger="load" delay={45} duration={0.9} />
        <p className="tagline">Fix enough of the GPU bill <span>to stay under budget</span></p>
        <p className="lede">Maya, finance lead at an AI company, uses this to decide how much of next year's GPU bill to fix so that annual spend stays under budget in at least {pct(1 - draft.max_breach, 0)} of modelled years.</p>
        <div className="legend"><Tag kind="public" /><Tag kind="assumption" /><Tag kind="simulated" /></div>
      </header>

      <main className="view" ref={content}>
      {error && <div className="banner bad">{error}</div>}
      {tab !== "budget" && <Labs tab={tab} inputs={pinned} result={result} />}

      <div hidden={tab !== "budget"}>
      <Reveal>
        <h2><span>01</span> Confirm the exposure</h2>
        <div className="grid two">
          <Card kind="public">
            <div className="card-head"><Tag kind="public" />
              <button className="ghost" onClick={() => loadSnap(true)}>Refresh from source</button></div>
            {snapError && <p className="warn">{snapError}</p>}
            {snap && quote && (<>
              <p className="big"><CountUp to={quote.usd_per_gpu_hour} decimals={2} prefix="$" duration={1.2} /> <small>per GPU-hour</small>{snap.stale && <span className="badge">Stale</span>}</p>
              <p className="quote-name">{quote.provider} · {quote.instance} · {quote.kind}, quoted per {quote.quoted_unit}</p>
              <p className="formula">Already per GPU-hour, so it is not divided again. One {snap.node_gpus}-GPU node = {snap.node_gpus} × {usd(quote.usd_per_gpu_hour, 2)} = {usd(snap.node_hour_price!, 2)} per node-hour before tax.</p>
              <dl>
                <dt>Provider page</dt><dd><a href={quote.source_url ?? "#"} target="_blank" rel="noreferrer">{quote.source_url}</a></dd>
                <dt>Source row</dt><dd>“{quote.source_quote}”</dd>
                <dt>Collected by</dt><dd><a href={snap.source_url} target="_blank" rel="noreferrer">{snap.source_name}</a> ({snap.licence.split(",")[0]})</dd>
                <dt>Observed</dt><dd>{utc(snap.observed_at)} ({snap.age_hours.toFixed(1)} h ago)</dd>
                <dt>Retrieved</dt><dd>{utc(snap.retrieved_at)}</dd>
                <dt>Snapshot</dt><dd>{snap.snapshot_id} · SHA-256 {snap.sha256.slice(0, 16)}… · {snap.offer_count} offers, {snap.rejected_count} rejected</dd>
                <dt>Composite</dt><dd>{snap.composite.missing_fixing ? "Missing fixing (fewer than 3 providers)" :
                  `${usd(snap.composite.usd_per_gpu_hour!, 2)} median of ${snap.composite.contributors} providers, range ${usd(snap.composite.min!, 2)} to ${usd(snap.composite.max!, 2)}`}</dd>
              </dl>
              {snap.warnings.map((w) => <p className="warn" key={w}>{w}</p>)}
              <button className="link" onClick={() => setShowOffers(!showOffers)}>{showOffers ? "Hide" : "Show"} {snap.comparables.length} H100 offers and Lambda reservations</button>
            </>)}
            {snap && !quote && <p className="warn">No eligible quote survives. Automatic pricing is suppressed; enter a start price to run a labelled scenario.</p>}
          </Card>

          <Card kind="assumption">
            <div className="card-head"><Tag kind="assumption" /></div>
            <div className="fields">
              <Field label="GPUs" value={draft.gpu_count} onChange={set("gpu_count")} min={1} />
              <Field label="Hours per month" value={draft.hours_per_month} onChange={set("hours_per_month")} min={1} max={744} />
              <Field label="Months" value={draft.months} onChange={set("months")} min={1} max={12} />
              <Field label="Annual budget" value={draft.budget_usd} onChange={set("budget_usd")} step={50000} prefix="$" />
              <Field label="Proposed fixed rate" value={draft.strike} onChange={set("strike")} step={0.05} prefix="$" suffix="/GPU-h" />
              <Field label="Cap premium" value={draft.cap_premium_per_hour} onChange={set("cap_premium_per_hour")} step={0.05} prefix="$" suffix="/GPU-h" />
              <Field label="Breach tolerance" value={+(draft.max_breach * 100).toFixed(4)} onChange={(v) => set("max_breach")(v / 100)} step={0.5} suffix="%" />
              <Field label="Start price override" value={draft.start_price ?? NaN} onChange={(v) => setDraft((d) => ({ ...d, start_price: Number.isFinite(v) ? v : null }))} step={0.01} prefix="$" />
            </div>
            {startPrice && Number.isFinite(planned) && planned > 0 && <p className="formula">Constant-price baseline: {num(draft.gpu_count)} GPUs × {num(draft.hours_per_month)} h × {draft.months} months = {num(planned)} GPU-hours × {usd(startPrice, 2)} = <b>{usd(planned * startPrice, 2)}</b></p>}
            <button className="primary" disabled={busy} onClick={() => run(draft)}>{busy ? "Simulating…" : dirty ? "Run analysis" : "Re-run analysis"}</button>
            {dirty && <span className="hint">Inputs changed; results below still use the previous inputs.</span>}
          </Card>
        </div>

        {showOffers && snap && (
          <Card kind="public offers-card">
            <div className="offers">
            <table>
              <thead><tr><th>Provider</th><th>Variant</th><th>Type</th><th>Instance</th><th>Stock</th><th className="r">USD / GPU-h</th></tr></thead>
              <tbody>{snap.comparables.map((o, i) => (
                <tr key={i} className={o === quote || (o.provider === quote?.provider && o.instance === quote?.instance) ? "sel" : ""}>
                  <td>{o.provider}{o.provider_stale && <span className="badge">Stale</span>}</td><td>{o.gpu}</td><td>{o.kind}</td>
                  <td>{o.instance ?? "unknown"}</td><td>{o.availability ?? "unknown"}</td><td className="r">{usd(o.usd_per_gpu_hour, 2)}</td></tr>))}</tbody>
            </table>
            {snap.reservations && (<>
              <h4>Reservations, kept separate from on-demand offers</h4>
              <table>
                <thead><tr><th>Plan</th><th>Duration</th><th>GPUs</th><th className="r">USD / GPU-h</th></tr></thead>
                <tbody>{snap.reservations.rows.map((r, i) => (
                  <tr key={i}><td>{r.plan}</td><td>{r.duration}</td><td>{r.gpu_count}</td><td className="r">{r.usd_per_gpu_hour ? usd(r.usd_per_gpu_hour, 2) : "on request"}</td></tr>))}</tbody>
              </table>
              <p className="note"><a href={snap.reservations.source_url} target="_blank" rel="noreferrer">{snap.reservations.source_name}</a>, retrieved {utc(snap.reservations.retrieved_at)}. {snap.reservations.note} A 2-week to 1-year band gives no distinct monthly maturities, so no forward curve is built from it.</p>
            </>)}
            <p className="note">{snap.composite.rule}</p>
          </div>
          </Card>
        )}
      </Reveal>

      {result && floating && hedged && cap && (<>
        <Reveal>
          <h2><span>02</span> Compare strategies</h2>
          {result.selected_ratio !== null ? (
            <div className="banner good verdict">
              <b>Fix {result.selected_ratio}% of planned hours.</b> It is the smallest hedge that keeps breaches at or under {pct(inputs.max_breach, 0)} in every seed
              ({Object.entries(result.per_seed).map(([s, r]) => `seed ${s}: ${pct(r.find((m) => m.ratio === result.selected_ratio)!.breach_rate)}`).join(", ")}).
              That fixes {num(result.selected_ratio / 100 * result.planned_hours)} GPU-hours at {usd(inputs.strike, 2)}.
            </div>
          ) : (
            <div className="banner bad verdict">
              <b>No tested hedge meets your {pct(inputs.max_breach, 0)} limit.</b> The closest is {result.selection.closest_ratio}% at {pct(result.selection.closest_breach_rate!)}, {(result.selection.gap! * 100).toFixed(3)} points over.
              Compare a smaller committed workload with flexible capacity for peak demand, a provider-specific reference or a higher budget.
            </div>
          )}

          <div className="kpis">
            <Kpi label={`Over budget, floating (seed ${seed0})`} to={floating.breach_rate * 100} decimals={3} suffix="%" tone="bad" />
            <Kpi label={`Over budget, ${ratio}% swap`} to={hedged.breach_rate * 100} decimals={3} suffix="%" tone={hedged.breach_rate <= inputs.max_breach ? "good" : "bad"} />
            <Kpi label="Worst 5% mean removed by the swap" to={Math.round(floating.cvar95 - hedged.cvar95)} prefix="$" />
            <Kpi label="Mean cost added by the swap" to={Math.round(hedged.mean_cost - floating.mean_cost)} prefix="$" />
          </div>

          <Card kind="simulated">
            <div className="card-head"><Tag kind="simulated" />
              <span className="meta">Seed {seed0} · {num(inputs.paths)} paths · same paths for every strategy · run {result.run_id}</span></div>
            <label className="slider wide">
              <span>Share of planned hours fixed by the swap <b>{ratio}%</b></span>
              <input type="range" min={0} max={100} step={result.candidate_ratios[1] - result.candidate_ratios[0]} value={ratio} onChange={(e) => setRatio(+e.target.value)} />
            </label>
            <div className="grid two">
              <div className="scroll-x" tabIndex={0}><table className="compare">
                <thead><tr><th>Seed {seed0}</th><th className="r" style={{ color: C.float }}>Floating</th><th className="r" style={{ color: C.swap }}>{ratio}% swap</th><th className="r" style={{ color: C.cap }}>Full annual cap</th></tr></thead>
                <tbody>
                  {metricLabels.map((label, i) => <tr key={label}><td>{label}</td>{cols.map((c, j) => <td className={j === 1 ? "r swapcell" : "r"} key={j}>{c?.[i]}</td>)}</tr>)}
                  <tr className="delta"><td>Mean cost vs floating</td><td className="r">—</td><td className="r">{signed(hedged.mean_cost - floating.mean_cost)}</td><td className="r">{signed(cap.mean_cost - floating.mean_cost)}</td></tr>
                  <tr className="delta"><td>Worst 5% mean vs floating</td><td className="r">—</td><td className="r">{signed(hedged.cvar95 - floating.cvar95)}</td><td className="r">{signed(cap.cvar95 - floating.cvar95)}</td></tr>
                </tbody>
              </table></div>
              <div>
                <div className="scroll-x" tabIndex={0}><table className="compare">
                  <thead><tr><th>Over budget at {ratio}%</th>{Object.keys(result.per_seed).map((s) => <th className="r" key={s}>Seed {s}</th>)}</tr></thead>
                  <tbody>
                    <tr><td>Breach rate</td>{Object.values(result.per_seed).map((r, i) => { const m = r.find((x) => x.ratio === ratio)!; return <td key={i} className={"r " + (m.breach_rate <= inputs.max_breach ? "ok" : "fail")}>{pct(m.breach_rate)}</td>; })}</tr>
                    <tr><td>Paths over budget</td>{Object.values(result.per_seed).map((r, i) => <td key={i} className="r">{num(r.find((x) => x.ratio === ratio)!.breaches)} / {num(Math.floor(inputs.max_breach * inputs.paths + 1e-9))} allowed</td>)}</tr>
                    <tr><td>95% sampling interval</td>{Object.values(result.per_seed).map((r, i) => { const m = r.find((x) => x.ratio === ratio)!; return <td key={i} className="r">{pct(m.breach_ci95[0], 2)} to {pct(m.breach_ci95[1], 2)}</td>; })}</tr>
                  </tbody>
                </table></div>
                <p className="note">The cap pays once at year end ({usd(cap.mean_payout)} mean payout, ± {usd(cap.mean_payout_se)} standard error), so interim invoices can still be high. Scenario swap rate from the simulated mean fixing: {usd(result.scenario_swap_rate[seed0].par_rate, 4)}; the {usd(inputs.strike, 2)} fixed rate is an assumed offer, not a dealer quote.</p>
              </div>
            </div>
            <div className="grid two">
              <div><h4>Annual cost distribution</h4>{histogram && <Plot data={histogram.data} layout={histogram.layout} />}
                <p className="note">Not drawn, above {usd(result.histogram.edges[result.histogram.edges.length - 1])}: {num(result.histogram.beyond.swap["0"])} floating, {num(result.histogram.beyond.swap[String(ratio)])} swap and {num(result.histogram.beyond.cap)} cap paths. They still count in every figure.</p></div>
              <div><h4>Breach frequency by hedge ratio</h4>{breachCurve && <Plot data={breachCurve.data} layout={breachCurve.layout} />}</div>
            </div>
            {result.warnings.filter((w) => !snap?.warnings.includes(w)).map((w) => <p className="warn" key={w}>{w}</p>)}
          </Card>
        </Reveal>

        <Reveal>
          <h2><span>03</span> Explain one outcome</h2>
          <Card kind="simulated">
            <div className="card-head"><Tag kind="simulated" /><span className="meta">Click any point to open that path's monthly ledger under the {ratio}% swap, whichever series the point belongs to. Dashed line is the budget per planned GPU-hour.</span></div>
            <div className="grid two">
              <div>{scatter && <Plot data={scatter.data} layout={scatter.layout} height={360} onPointClick={(p) => openPath(p as number)} />}</div>
              <div>
                {!ledger && <p className="empty">No path selected. <button className="link" onClick={() => openPath(result.path_sample.paths.reduce((a, b) => (b.invoice > a.invoice ? b : a)).path)}>Open the most expensive unhedged year</button></p>}
                {ledger && (<>
                  <div className="card-head"><b>Seed {ledger.seed}, path {ledger.path}, {Math.round(ledger.hedge_ratio * 100)}% swap</b>
                    <button className="ghost" onClick={exportCsv}>Export CSV</button></div>
                  <div className="scroll-x" tabIndex={0}><table className="ledger">
                    <thead><tr><th>Mo</th><th className="r">Planned h</th><th className="r">Billed h</th><th className="r">Index</th><th className="r">Provider</th><th className="r">Invoice</th><th className="r">Settlement</th><th className="r">Net cost</th></tr></thead>
                    <tbody>
                      {ledger.rows.map((r) => (
                        <tr key={r.month}><td>{r.month}</td><td className="r">{num(r.planned_hours)}</td><td className="r">{num(r.billed_hours)}</td><td className="r">{usd(r.reference_rate, 2)}</td><td className="r">{usd(r.provider_price, 2)}</td>
                          <td className="r">{usd(r.gross_invoice)}</td><td className={"r " + (r.settlement >= 0 ? "ok" : "fail")}>{signed(r.settlement)}</td><td className="r">{usd(r.net_cost)}</td></tr>))}
                      <tr className="total"><td>Sum</td><td /><td className="r">{num(ledger.totals.billed_hours)}</td><td /><td /><td className="r">{usd(ledger.totals.gross_invoice)}</td><td className="r">{signed(ledger.totals.settlement)}</td><td className="r">{usd(ledger.totals.net_cost)}</td></tr>
                    </tbody>
                  </table></div>
                  <p className="note">Reconciles to the annual figure {usd(ledger.annual_cost, 2)} (difference {usd(Math.abs(ledger.reconciliation_difference), 2)}), which is {ledger.annual_cost > inputs.budget_usd ? "over" : "within"} the {usd(inputs.budget_usd)} budget.
                    Split: fixed cost {usd(ledger.decomposition.fixed_cost)} + unmatched volume {usd(ledger.decomposition.unmatched_volume)} + provider spread {usd(ledger.decomposition.provider_spread)}. A positive settlement is paid to the buyer. The ledger shows swap cash flows only; on this path the full annual cap would pay {usd(ledger.cap_payout)}.</p>
                </>)}
              </div>
            </div>
          </Card>
        </Reveal>

        <Reveal>
          <h2><span>04</span> Explore a failure</h2>
          <Card kind="simulated">
            <div className="card-head"><Tag kind="simulated" /><span className="meta">Change one assumption and re-run on the same random draws. The original result stays in its own column.</span></div>
            <div className="grid three">
              <Slider label="Dispersion in billed hours" value={stressDraft.demand} min={0.10} max={0.25} step={0.01} base={inputs.demand} onChange={(v) => setStressDraft((s) => ({ ...s, demand: v }))} />
              <Slider label="Provider spread scale" value={stressDraft.basis} min={0.0} max={0.25} step={0.01} base={inputs.basis} onChange={(v) => setStressDraft((s) => ({ ...s, basis: v }))} />
              <Slider label="Index volatility" value={stressDraft.sigma} min={0.10} max={0.60} step={0.01} base={inputs.sigma} onChange={(v) => setStressDraft((s) => ({ ...s, sigma: v }))} />
            </div>
            <button className="primary" disabled={stressBusy} onClick={runStress}>{stressBusy ? "Simulating…" : "Run stressed scenario"}</button>
            {stress && (<>
              <div className="scroll-x" tabIndex={0}><table className="compare stress">
                <thead><tr><th /><th className="r">Original</th><th className="r">Stressed</th></tr></thead>
                <tbody>
                  <tr><td>Inputs</td><td className="r">hours {pct(inputs.demand, 0)}, spread {pct(inputs.basis, 0)}, volatility {pct(inputs.sigma, 0)}</td>
                    <td className="r">hours {pct(stress.resolved_inputs.demand, 0)}, spread {pct(stress.resolved_inputs.basis, 0)}, volatility {pct(stress.resolved_inputs.sigma, 0)}</td></tr>
                  <tr><td>Selected hedge</td><td className="r">{result.selected_ratio !== null ? result.selected_ratio + "%" : "None"}</td>
                    <td className={"r " + (stress.selected_ratio === null ? "fail" : "ok")}>{stress.selected_ratio !== null ? stress.selected_ratio + "%" : "None, target infeasible"}</td></tr>
                  {[90, 95, 100].filter((r) => result.candidate_ratios.includes(r)).map((r) => (
                    <tr key={r}><td>Over budget at {r}% (seed {seed0})</td><td className="r">{pct(result.per_seed[seed0].find((m) => m.ratio === r)!.breach_rate)}</td>
                      <td className="r">{pct(stress.per_seed[seed0].find((m) => m.ratio === r)!.breach_rate)}</td></tr>))}
                  <tr><td>Unhedged worst 5% mean</td><td className="r">{usd(floating.cvar95)}</td><td className="r">{usd(stress.per_seed[seed0][0].cvar95)}</td></tr>
                </tbody>
              </table></div>
              {stress.selected_ratio === null && <div className="banner bad">No tested hedge meets your {pct(inputs.max_breach, 0)} limit. Your hours can vary more than the fixed contract covers. Compare a smaller committed workload with flexible capacity for peak demand.</div>}
            </>)}
            <h4>One change at a time, seed {seed0}</h4>
            <div className="scroll-x" tabIndex={0}><table className="compare">
              <thead><tr><th>Scenario</th><th className="r">Breach at 90%</th><th className="r">First passing ratio</th><th>Interpretation</th></tr></thead>
              <tbody>{result.stress_tests.map((s) => (
                <tr key={s.scenario}><td>{s.scenario}</td><td className="r">{s.breach_at_90 !== null ? pct(s.breach_at_90) : "n/a"}</td>
                  <td className={"r " + (s.first_passing_ratio === null ? "fail" : "")}>{s.first_passing_ratio !== null ? s.first_passing_ratio + "%" : "None"}</td><td>{s.interpretation}</td></tr>))}</tbody>
            </table></div>
          </Card>
        </Reveal>

        <Reveal>
          <h2><span>05</span> How the numbers were produced</h2>
          <div className="grid two">
            <Card kind="">
              <div className="scroll-x" tabIndex={0}><table className="compare">
                <tbody>{result.calculation_examples.map((e) => <tr key={e.label}><td>{e.label}</td><td>{e.formula}</td><td className="r">{Math.abs(e.value) > 1000 && !e.label.includes("hours") ? usd(e.value, 2) : num(e.value)}</td></tr>)}</tbody>
              </table></div>
              <p className="note">Model {result.model_version} · snapshot {result.snapshot?.snapshot_id ?? "none"} · SHA-256 {result.snapshot?.sha256.slice(0, 16) ?? "n/a"}… · start price {usd(result.resolved_inputs.start_price, 2)}{result.scenario_mode ? " (user-entered scenario)" : ""}</p>
            </Card>
            <Card kind="assumption">
              <div className="card-head"><Tag kind="assumption" /></div>
              <p className="formula">Reference price: mean-reverting log price, reversion {result.resolved_inputs.kappa}/yr, long-run median {usd(result.resolved_inputs.long_run_price, 2)}, volatility {pct(inputs.sigma, 0)}. Provider price = index × lognormal spread ({pct(inputs.basis, 0)}). Billed hours = plan × clip(1 + {pct(inputs.demand, 0)} × Z, 0.5, 1.5).</p>
              <ul>{result.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
            </Card>
          </div>
        </Reveal>
      </>)}
      </div>
      </main>
      <footer>Scenario study, not a market valuation, a tradable quote or investment advice. Price data: GPU Rental Prices (CC BY 4.0) and Lambda list prices.</footer>
    </div>
  );
}
