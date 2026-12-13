import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { gsap } from "gsap";
import { useGSAP } from "@gsap/react";
import Plot from "./Plot";
import { Analysis, Inputs, v2get, v2post } from "./api";
import { C, Card, Field, Tag, num, pct, signed, usd } from "./ui";

export const TABS = [
  { id: "budget", label: "Budget decision" },
  { id: "stress", label: "Reverse stress" },
  { id: "site", label: "Site risk" },
  { id: "ops", label: "Telemetry twin" },
  { id: "options", label: "Options" },
  { id: "portfolio", label: "GPU mix" },
  { id: "lender", label: "Lender view" },
  { id: "analyst", label: "Analyst" },
  { id: "history", label: "Historical replay" },
] as const;
export type TabId = (typeof TABS)[number]["id"];

type Props = { inputs: Inputs; result: Analysis | null };

/** Fetch on mount and whenever `key` changes; keeps the last good value while reloading. */
function useLoad<T = any>(key: string, load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    setBusy(true); setError("");
    load().then((d) => { if (live) setData(d); }).catch((e) => { if (live) setError(e.message); }).finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [key]); // eslint-disable-line
  return { data, error, busy };
}

function Status({ busy, error }: { busy: boolean; error: string }) {
  if (error) return <div className="banner bad">{error}</div>;
  return busy ? <p className="note">Calculating…</p> : null;
}

const Notes = ({ items }: { items?: string[] }) => (items?.length ? <ul>{items.map((n) => <li key={n}>{n}</li>)}</ul> : null);
const Warns = ({ items }: { items?: string[] }) => <>{items?.map((w) => <p className="warn" key={w}>{w}</p>)}</>;
const Stat = ({ label, children }: { label: string; children: ReactNode }) => <div><span>{label}</span><b>{children}</b></div>;
const Table = ({ children, className = "" }: { children: ReactNode; className?: string }) => (
  <div className="scroll-x" tabIndex={0}><table className={className}>{children}</table></div>
);
const valid = (o: Record<string, unknown>) => Object.values(o).every((v) => typeof v !== "number" || Number.isFinite(v));

// ---------- reverse stress ----------

function Stress({ inputs }: Props) {
  const [ratio, setRatio] = useState<number | null>(null);
  const { data, error, busy } = useLoad(JSON.stringify([inputs, ratio]), () => v2post("reverse", { ...inputs, hedge_ratio: ratio }));
  const [out, setOut] = useState({ gpus: 8, hours: 24, replacement_rate: 6.5, contract_rate: 4.59, credited: true });
  const outage = useLoad(JSON.stringify(out), () => (valid(out) ? v2post("outage", out) : Promise.reject(new Error("Enter every outage input."))));
  const curve = useMemo(() => data && ({
    data: [{ type: "scatter", mode: "lines+markers", x: data.required_budget_by_ratio.map((r: any) => r.ratio), y: data.required_budget_by_ratio.map((r: any) => r.required_budget),
      line: { color: C.swap }, hovertemplate: "%{x}% hedged<br>needs %{y:$,.0f}<extra></extra>" }] as Plotly.Data[],
    layout: { showlegend: false, xaxis: { title: { text: "Share of planned hours hedged" }, ticksuffix: "%", gridcolor: C.grid },
      yaxis: { title: { text: `Budget for ${pct(data.confidence, 0)} of years` }, tickformat: "$.3s", gridcolor: C.grid },
      shapes: [{ type: "line", x0: 0, x1: 100, y0: inputs.budget_usd, y1: inputs.budget_usd, line: { color: C.budget, dash: "dash", width: 1.5 } }] } as Partial<Plotly.Layout>,
  }), [data, inputs.budget_usd]);
  const sa = data?.strike_allowance;
  return (<>
    <h2><span>R1</span> What breaks the budget?</h2>
    <Status busy={busy && !data} error={error} />
    {data && (<>
      <div className="grid two">
        <Card kind="simulated">
          <div className="card-head"><Tag kind="simulated" /><span className="meta">larger of the two seeds</span></div>
          <div className="stat">
            <Stat label="Lowest budget estimate">{usd(data.minimum_budget.budget_estimate)}</Stat>
            <Stat label="At hedge ratio">{data.minimum_budget.ratio}%</Stat>
            <Stat label="Extra budget needed">{usd(data.minimum_budget.extra_budget)}</Stat>
          </div>
          {curve && <Plot data={curve.data} layout={curve.layout} height={260} />}
        </Card>
        <Card kind="">
          <div className="card-head"><b>Maximum affordable average price</b><span className="meta">fixed volume, perfect index match</span></div>
          <p className="formula">S_max = (budget / Q − h × K) / (1 − h), with budget / Q = {usd(data.budget_per_hour, 4)}</p>
          <Table><thead><tr><th>Hedge</th><th className="r">Price that exhausts the budget</th></tr></thead>
            <tbody>{data.max_price.filter((r: any) => r.ratio % 20 === 0 || r.ratio === 95).map((r: any) => (
              <tr key={r.ratio}><td>{r.ratio}%</td><td className="r">{r.max_price === null ? "No finite threshold" : r.max_price <= 0 ? "Over budget at any price" : usd(r.max_price, 4)}</td></tr>))}</tbody></Table>
        </Card>
      </div>
      <h2><span>R2</span> Scenario laboratory</h2>
      <Card kind="simulated">
        <Table><thead><tr><th>Scenario</th><th className="r">Best ratio</th><th className="r">Budget estimate</th><th className="r">Extra budget needed</th></tr></thead>
          <tbody>{data.scenarios.map((s: any) => (<tr key={s.scenario}><td>{s.scenario}{Object.keys(s.change).length > 0 && <span className="meta"> · {Object.entries(s.change).map(([k, v]) => `${k} ${v}`).join(", ")}</span>}</td>
            <td className="r">{s.ratio}%</td><td className="r">{usd(s.budget_estimate)}</td><td className={"r " + (s.extra_budget > 0 ? "fail" : "ok")}>{usd(s.extra_budget)}</td></tr>))}</tbody></Table>
        <Notes items={data.notes} />
      </Card>
      <div className="grid two" style={{ marginTop: 16 }}>
        <Card kind="simulated">
          <div className="card-head"><b>Room to negotiate the fixed rate</b>
            <label className="meta">at hedge <select value={data.hedge_ratio} onChange={(e) => setRatio(+e.target.value)}>
              {data.required_budget_by_ratio.filter((r: any) => r.ratio > 0).map((r: any) => <option key={r.ratio} value={r.ratio}>{r.ratio}%</option>)}</select></label></div>
          {sa && (<div className="stat">
            <Stat label={`Budget headroom at the ${pct(data.confidence, 0)} level`}><span className={sa.headroom_usd < 0 ? "fail" : ""}>{usd(sa.headroom_usd)}</span></Stat>
            <Stat label="Allowance per hedged hour">{usd(sa.allowance_per_hedged_hour, 4)}</Stat>
            <Stat label="Highest workable fixed rate">{usd(sa.upper_strike, 4)}</Stat>
            <Stat label="Cost of each extra $0.01">{usd(sa.cost_of_one_cent, 2)}</Stat>
          </div>)}
          {sa && sa.headroom_usd < 0 && <p className="warn">At this ratio the {pct(data.confidence, 0)} cost level is already above the budget; the fixed rate would have to fall.</p>}
        </Card>
        <Card kind="assumption">
          <div className="card-head"><Tag kind="assumption" /><b>Outage example</b></div>
          <div className="fields">
            <Field label="GPUs lost" value={out.gpus} onChange={(v) => setOut({ ...out, gpus: v })} min={1} />
            <Field label="Hours" value={out.hours} onChange={(v) => setOut({ ...out, hours: v })} min={1} />
            <Field label="Replacement rate" value={out.replacement_rate} onChange={(v) => setOut({ ...out, replacement_rate: v })} step={0.1} prefix="$" />
            <Field label="Contract rate" value={out.contract_rate} onChange={(v) => setOut({ ...out, contract_rate: v })} step={0.01} prefix="$" />
          </div>
          <label className="note"><input type="checkbox" checked={out.credited} onChange={(e) => setOut({ ...out, credited: e.target.checked })} /> Original supplier credits the failed hours</label>
          {outage.error && <p className="warn">{outage.error}</p>}
          {outage.data && !outage.error && <p className="formula">{num(outage.data.lost_hours)} lost GPU-hours: replacement {usd(outage.data.replacement_invoice, 2)} − credit {usd(outage.data.credit, 2)} = <b>{usd(outage.data.incremental_cost, 2)}</b> incremental cost. A price swap does not cover this.</p>}
        </Card>
      </div>
    </>)}
  </>);
}

// ---------- physical site risk ----------

const SITE = { lat: 39.0168, lng: -77.4597, gpus: 64, downtime_share: 1, replacement_rate: 6.5, contract_rate: 4.59, credited: true };

function Site() {
  const [f, setF] = useState(SITE);
  const [tick, setTick] = useState(0);
  const live = useRef(false);
  const { data, error, busy } = useLoad(JSON.stringify([f, tick]), () => {
    const refresh = live.current;
    live.current = false;
    return valid(f) ? v2post("site", { ...f, refresh }) : Promise.reject(new Error("Enter every value."));
  });
  const s = (k: keyof typeof SITE, scale = 1) => (v: number) => setF({ ...f, [k]: v / scale });
  const o = data?.outage;
  return (<>
    <h2><span>S1</span> Where the GPUs run</h2>
    <div className="grid two">
      <Card kind="public">
        <div className="card-head"><Tag kind="public" /><span className="meta">{data ? `${data.source_name}, retrieved ${data.retrieved_at.replace("T", " ").replace("Z", " UTC")}` : "West Kite lookup"}</span></div>
        <div className="fields">
          <Field label="Latitude" value={f.lat} onChange={s("lat")} step={0.0001} />
          <Field label="Longitude" value={f.lng} onChange={s("lng")} step={0.0001} />
        </div>
        <div className="actions">
          <button className="ghost" disabled={busy} onClick={() => { live.current = true; setTick(tick + 1); }}>Fetch live from West Kite (about $0.01)</button>
          {data && <span className={"pill " + (data.stale || data.refresh_failed ? "warnp" : "")}>{data.stale ? "Stale" : data.refresh_failed ? "Live lookup failed" : "Archived, hash verified"}</span>}
        </div>
        <Status busy={busy && !data} error={error} />
        {data && !error && (<>
          <Table><thead><tr><th>Reading</th><th>Value</th><th>Detail</th></tr></thead>
            <tbody>{data.checks.map((c: any) => (<tr key={c.label}><td>{c.label}</td>
              <td className={c.tone === "good" ? "ok" : c.tone === "bad" ? "fail" : ""}>{c.value ?? "n/a"}</td><td className="meta">{c.detail}</td></tr>))}</tbody></Table>
          {data.missing.length > 0 && <p className="note">Missing, not zero: {data.missing.map((m: any) => `${m.field} (${m.reason})`).join(", ")}.</p>}
          <p className="note">Lookup {data.site_id} · sha256 {data.sha256.slice(0, 12)} · sources: {data.sources.map((x: any) => x.publisher).join("; ")}.</p>
        </>)}
      </Card>
      <Card kind="assumption">
        <div className="card-head"><Tag kind="assumption" /><b>Grid outages turned into cost</b></div>
        <div className="fields three">
          <Field label="GPUs at the site" value={f.gpus} onChange={s("gpus")} min={1} />
          <Field label="Outage hours lost" value={+(f.downtime_share * 100).toFixed(4)} onChange={s("downtime_share", 100)} step={10} min={0} max={100} suffix="%" />
          <Field label="Replacement rate" value={f.replacement_rate} onChange={s("replacement_rate")} step={0.1} prefix="$" />
          <Field label="Contract rate" value={f.contract_rate} onChange={s("contract_rate")} step={0.01} prefix="$" />
        </div>
        <label className="note"><input type="checkbox" checked={f.credited} onChange={(e) => setF({ ...f, credited: e.target.checked })} /> Original supplier credits the failed hours</label>
        {data && !error && !o && <p className="warn">No grid outage record for this point; no cost is assumed.</p>}
        {o && !error && (<>
          <Table><thead><tr><th>{o.county}</th>{Object.keys(o.hours_by_year).map((y) => <th key={y} className="r">{y}</th>)}</tr></thead>
            <tbody><tr><td>Hours without power per customer</td>{Object.entries(o.hours_by_year).map(([y, h]: any) => <td key={y} className={"r " + (y === o.worst_year ? "fail" : "")}>{h}</td>)}</tr></tbody></Table>
          <div className="stat">
            <Stat label="Expected yearly cost">{usd(o.expected.incremental_cost)}</Stat>
            <Stat label={`Worst year (${o.worst_year})`}>{usd(o.worst.incremental_cost)}</Stat>
            <Stat label="Lost GPU-hours, expected">{num(o.expected.lost_hours, 1)}</Stat>
          </div>
          <p className="formula">{num(f.gpus)} GPUs × {num(o.mean_hours, 3)} h average × {pct(f.downtime_share, 0)} lost = {num(o.expected.lost_hours, 1)} GPU-hours; replacement {usd(o.expected.replacement_invoice, 2)} − credit {usd(o.expected.credit, 2)}.</p>
        </>)}
      </Card>
    </div>
    {data && !error && (<>
      <h2><span>S2</span> Limits on new capacity</h2>
      <Card kind="public">
        {data.moratoriums.length === 0 ? <p className="note">No data centre moratorium recorded here. West Kite lists researched actions only, so none recorded is not proof of none.</p> : (
          <Table><thead><tr><th>Jurisdiction</th><th>Status</th><th>Scope</th><th>Checked</th></tr></thead>
            <tbody>{data.moratoriums.map((m: any) => (<tr key={m.jurisdiction}><td>{m.source_url ? <a href={m.source_url} target="_blank" rel="noreferrer">{m.jurisdiction}</a> : m.jurisdiction}</td>
              <td className={m.in_force ? "fail" : ""}>{m.in_force ? "In force" : m.status}</td><td className="meta">{m.scope}</td><td>{m.checked_on}</td></tr>))}</tbody></Table>)}
        <Warns items={data.warnings} />
        <Notes items={data.notes} />
      </Card>
    </>)}
  </>);
}

// ---------- telemetry twin ----------

function Ops() {
  const [billing, setBilling] = useState<"flexible" | "take_or_pay">("flexible");
  const [state, setState] = useState<any>(null);
  const [ingest, setIngest] = useState<any>(null);
  const [live, setLive] = useState(false);
  const [error, setError] = useState("");
  const [release, setRelease] = useState(16);
  const feed = useRef<HTMLDivElement>(null);
  const act = (p: Promise<any>) => p.then((r) => { setError(""); if (r.ingest) setIngest(r.ingest); }).catch((e) => setError(e.message));

  useEffect(() => {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/v2/stream`);
    ws.onopen = () => setLive(true);
    ws.onclose = () => setLive(false);
    ws.onmessage = (m) => { const s = JSON.parse(m.data); if (s.hours.contract_id === "c8") setState(s); };
    return () => ws.close();
  }, []);
  // Register the demo contract only when the server has none or the billing rule changes, so revisiting the tab keeps its record.
  const known = useRef<string | null>(null);
  const register = () => { known.current = billing; setIngest(null); return v2post("contracts", { contract_id: "c8", billing }); };
  useEffect(() => {
    if (known.current === billing) return;
    if (known.current !== null) { act(register()); return; }
    known.current = billing;
    v2get("twin/c8").then((s) => { known.current = s.hours.billing; setState(s); setBilling(s.hours.billing); }).catch(() => act(register()));
  }, [billing]); // eslint-disable-line
  useGSAP(() => {
    const mm = gsap.matchMedia();
    mm.add("(prefers-reduced-motion: no-preference)", () => { gsap.fromTo(".stat b", { opacity: 0.3 }, { opacity: 1, duration: 0.4, overwrite: true }); });
    return () => mm.revert();
  }, { scope: feed, dependencies: [state?.run_id] });

  const h = state?.hours, p = state?.proposal;
  return (<div ref={feed}>
    <h2><span>T1</span> Measure the hours that count</h2>
    {error && <div className="banner bad">{error}</div>}
    <div className="grid two">
      <Card kind="assumption">
        <div className="card-head"><span className="tag tag-assumption">Synthetic replay</span>
          <span className={"pill " + (live ? "" : "bad")}>{live ? "Live stream connected" : "Stream offline"}</span></div>
        <p className="note">Contract c8: 64 GPUs × 730 h. Device events are a declared synthetic replay, not real cluster telemetry. Each replay posts one 60-second sample per GPU per minute to <code>POST /v2/telemetry</code>.</p>
        <label className="field"><span>Billing rule</span>
          <select className="cellin" value={billing} onChange={(e) => setBilling(e.target.value as any)}>
            <option value="flexible">Flexible: billed hours fall after a confirmed release</option>
            <option value="take_or_pay">Take-or-pay: the full reservation is always billed</option></select></label>
        <div className="actions">
          <button className="primary" onClick={() => act(v2post("telemetry/replay", { contract_id: "c8", minutes: 30, busy_drop: 0.6 }))}>Replay 30 min, workload falls 60%</button>
          <button className="ghost" onClick={() => act(v2post("telemetry/replay", { contract_id: "c8", minutes: 30, busy_drop: 0.6 }))}>Send the same events again</button>
          <button className="ghost" onClick={() => act(register().then(() => v2post("telemetry/replay", { contract_id: "c8", minutes: 10, busy_drop: 0, gap_minutes: 45 })))}>Reset, then replay a feed that stopped 45 min ago</button>
        </div>
        <div className="actions">
          <Field label="GPUs released" value={release} onChange={setRelease} min={0} max={64} />
          <button className="ghost" disabled={!Number.isFinite(release)} onClick={() => act(v2post("contracts/c8/release", { released_gpus: release }))}>Confirm release</button>
          <button className="ghost" onClick={() => act(register())}>Reset</button>
        </div>
        {ingest && <p className="formula">Last post: {num(ingest.accepted)} accepted, {num(ingest.duplicates)} duplicates ignored, {ingest.rejected.length} rejected · snapshot {ingest.snapshot}</p>}
      </Card>
      <Card kind="">
        <div className="card-head"><b>Reconciled record</b>{h && <span className={"pill " + (h.telemetry_stale ? "warnp" : "")}>{h.telemetry_stale ? "Telemetry stale" : "Telemetry fresh"}</span>}</div>
        {h && (<>
          <div className="stat">
            <Stat label="Reserved GPU-hours">{num(h.reserved_hours, 1)}</Stat>
            <Stat label="Available">{num(h.available_hours, 1)}</Stat>
            <Stat label="Busy">{num(h.busy_hours, 1)}</Stat>
            <Stat label="Unknown (no sample)">{num(h.unknown_hours, 1)}</Stat>
            <Stat label="Utilisation">{h.utilisation === null ? "n/a" : pct(h.utilisation, 1)}</Stat>
            <Stat label="Events stored">{num(h.events)}</Stat>
          </div>
          <p className="note">{h.billing_rule}</p>
          <p className="note">Run {state.run_id} · source time {h.window_end ? String(h.window_end).replace("T", " ").slice(0, 19) + " UTC" : "none"} · {state.source}</p>
          <Warns items={state.warnings} />
        </>)}
      </Card>
    </div>
    <h2><span>T2</span> Resize the hedge after demand changes</h2>
    {p && (<Card kind="">
      <Table><thead><tr><th>Next delivery month</th><th className="r">Value</th></tr></thead><tbody>
        <tr><td>Forecast billable hours</td><td className="r">{num(p.forecast_hours)}</td></tr>
        <tr><td>Open swap hours</td><td className="r">{num(p.open_hours)}</td></tr>
        <tr><td>Effective hedge ratio</td><td className={"r " + (p.review ? "fail" : "")}>{p.effective_ratio === null ? "Undefined" : pct(p.effective_ratio, 2)}</td></tr>
        <tr><td>Hours above forecast</td><td className="r">{num(p.hours_above_forecast)}</td></tr>
        <tr><td>Target hours at {pct(p.selected_ratio, 0)}</td><td className="r">{num(p.target_hours)}</td></tr>
        <tr className="total"><td>Proposed change</td><td className="r">{p.adjustment === 0 ? "0" : (p.adjustment > 0 ? "+" : "−") + num(Math.abs(p.adjustment))} h</td></tr>
      </tbody></Table>
      <p className="formula">effective ratio = open ÷ forecast · target = selected ratio × forecast · change = target − open</p>
      <p className="note">{p.review ? "Review needed. " : "No review needed. "}{p.note} {state.note}</p>
    </Card>)}
  </div>);
}

// ---------- options ----------

function Options({ inputs }: Props) {
  const [k, setK] = useState(inputs.strike);
  const tenors = [1, 3, 6, 12].filter((t) => t <= inputs.months);
  const [picked, setTenor] = useState(12);
  const tenor = tenors.includes(picked) ? picked : tenors[tenors.length - 1];
  const [sigma, setSigma] = useState(inputs.sigma);
  const ok = Number.isFinite(k) && k > 0;
  const { data, error, busy } = useLoad(JSON.stringify([inputs, k, tenor, sigma]), () =>
    ok ? v2post("options", { ...inputs, sigma, option_strike: k, tenor }) : Promise.reject(new Error("Enter a positive option strike.")));
  const heat = useMemo(() => data && ({
    data: [{ type: "heatmap", z: data.surface.payout, x: data.surface.strikes.map((s: number) => usd(s, 2)), y: data.surface.tenors.map((t: number) => `${t} mo`),
      colorscale: [[0, "#0b1017"], [1, C.cap]], texttemplate: "%{z:.4f}", hovertemplate: "Strike %{x}, %{y}<br>%{z:.4f} USD per hour<extra></extra>", showscale: false }] as Plotly.Data[],
    layout: { xaxis: { title: { text: "Strike" }, type: "category" }, yaxis: { title: { text: "Averaging period" }, type: "category", autorange: "reversed" } } as Partial<Plotly.Layout>,
  }), [data]);
  const g = data?.greeks;
  return (<>
    <h2><span>O1</span> Modelled payout surface</h2>
    <Status busy={busy && !data} error={error} />
    {data && (<div className="grid two">
      <Card kind="simulated">
        <div className="card-head"><Tag kind="simulated" /><span className="meta">seed {data.seed}, USD per hedged GPU-hour</span></div>
        <div className="slider"><span>Index volatility <b>{pct(sigma, 0)}</b></span>
          <input type="range" min={0.1} max={0.8} step={0.05} value={sigma} onChange={(e) => setSigma(+e.target.value)} aria-label="Index volatility" /></div>
        {heat && <Plot data={heat.data} layout={heat.layout} height={260} />}
        <p className="note">Shape checks: {Object.entries(data.surface.checks).map(([n, v]) => `${n.replace("_", " ")} ${v ? "✓" : "✗"}`).join(" · ")}</p>
      </Card>
      <Card kind="simulated">
        <div className="card-head"><b>Sensitivities of one call</b><span className="meta">spot {usd(data.spot, 2)}</span></div>
        <div className="fields">
          <Field label="Option strike" value={k} onChange={setK} step={0.05} prefix="$" />
          <label className="field"><span>Averaging period</span><select className="cellin" value={tenor} onChange={(e) => setTenor(+e.target.value)}>
            {tenors.map((t) => <option key={t} value={t}>{t} months</option>)}</select></label>
        </div>
        {g && !error && (<Table><tbody>
          <tr><td>Value per hedged hour</td><td className="r">{usd(g.value, 4)}</td><td className="meta">× {num(data.tenor_hours)} h over {data.tenor} mo = {usd(g.value * data.tenor_hours)}</td></tr>
          <tr><td>Delta</td><td className="r">{g.delta.toFixed(4)}</td><td>{g.unstable.delta ? <span className="pill bad">Unstable</span> : <span className="meta">half-bump {g.delta_half_bump.toFixed(4)}</span>}</td></tr>
          <tr><td>Gamma</td><td className="r">{g.gamma.toFixed(4)}</td><td>{g.unstable.gamma ? <span className="pill bad">Unstable</span> : <span className="meta">half-bump {g.gamma_half_bump.toFixed(4)}</span>}</td></tr>
          <tr><td>Vega</td><td className="r">{usd(g.vega_per_vol_point, 4)}</td><td className="meta">per +1 volatility point</td></tr>
          <tr><td>Rho</td><td className="r">{usd(g.rho_per_rate_point, 4)}</td><td className="meta">per +1 rate point</td></tr>
          <tr><td>Theta</td><td className="r">{usd(g.theta_one_month_shorter, 4)}</td><td className="meta">one month shorter averaging</td></tr>
        </tbody></Table>)}
        <Notes items={data.notes} />
      </Card>
    </div>)}
  </>);
}

// ---------- portfolio ----------

type Cfg = { name: string; cost_per_hour: number; units_per_hour: number; capacity_hours: number; volatility: number };
const CFGS: Cfg[] = [
  { name: "Config A", cost_per_hour: 4, units_per_hour: 1, capacity_hours: 6000, volatility: 0 },
  { name: "Config B", cost_per_hour: 5, units_per_hour: 1.5, capacity_hours: 4000, volatility: 0 },
];

function Portfolio() {
  const [cfgs, setCfgs] = useState<Cfg[]>(CFGS);
  const [work, setWork] = useState(10_000);
  const [risk, setRisk] = useState(0);
  const [corr, setCorr] = useState(0.3);
  const body = { configs: cfgs, workload_units: work, risk_weight: risk, correlation: corr };
  const ok = valid(body) && cfgs.every(valid);
  const { data, error } = useLoad(JSON.stringify(body), () => (ok ? v2post("portfolio", body) : Promise.reject(new Error("Enter every value."))));
  const edit = (i: number, key: keyof Cfg, v: string) => setCfgs(cfgs.map((c, j) => (j === i ? { ...c, [key]: key === "name" ? v : v === "" ? NaN : +v } : c)));
  return (<>
    <h2><span>P1</span> Buy work, not GPU-hours</h2>
    <div className="grid two">
      <Card kind="assumption">
        <div className="card-head"><Tag kind="assumption" /><span className="meta">illustrative throughput, not benchmarks</span></div>
        <Table><thead><tr><th>Configuration</th><th>$ / hour</th><th>Units / hour</th><th>Capacity h</th><th>Price volatility</th><th /></tr></thead>
          <tbody>{cfgs.map((c, i) => (<tr key={i}>
            <td><input className="cellin" aria-label="Name" value={c.name} onChange={(e) => edit(i, "name", e.target.value)} /></td>
            {(["cost_per_hour", "units_per_hour", "capacity_hours", "volatility"] as const).map((key) => (
              <td key={key}><input className="cellin" aria-label={key} type="number" step={key === "volatility" ? 0.05 : key === "capacity_hours" ? 500 : 0.1} value={Number.isFinite(c[key]) ? c[key] : ""} onChange={(e) => edit(i, key, e.target.value)} /></td>))}
            <td>{cfgs.length > 1 && <button className="link" onClick={() => setCfgs(cfgs.filter((_, j) => j !== i))}>Remove</button>}</td></tr>))}</tbody></Table>
        <div className="actions">
          <button className="ghost" disabled={cfgs.length >= 12} onClick={() => setCfgs([...cfgs, { name: `Config ${String.fromCharCode(65 + cfgs.length)}`, cost_per_hour: 3, units_per_hour: 0.6, capacity_hours: 5000, volatility: 0.3 }])}>Add configuration</button>
        </div>
        <div className="fields three" style={{ marginTop: 12 }}>
          <Field label="Work units required" value={work} onChange={setWork} step={500} min={1} />
          <Field label="Tail-risk weight" value={risk} onChange={setRisk} step={0.5} min={0} />
          <Field label="Price correlation" value={corr} onChange={setCorr} step={0.1} min={0} max={0.95} />
        </div>
      </Card>
      <Card kind="simulated">
        <div className="card-head"><b>Cheapest feasible allocation</b></div>
        {error && <p className="warn">{error}</p>}
        {data && !error && !data.feasible && (<>
          <div className="banner bad">Infeasible: {num(data.missing_units, 1)} units are missing. Maximum deliverable is {num(data.max_units, 1)} of {num(work)}.</div>
          <p className="note">{data.reason}</p></>)}
        {data && !error && data.feasible && (<>
          <Table><thead><tr><th>Configuration</th><th className="r">Hours</th><th className="r">Units</th><th className="r">$ / unit</th><th className="r">Cost</th></tr></thead>
            <tbody>{data.allocation.map((a: any) => (<tr key={a.name}><td>{a.name}</td><td className="r">{num(a.hours, 1)}</td><td className="r">{num(a.units, 1)}</td><td className="r">{usd(a.cost_per_unit, 2)}</td><td className="r">{usd(a.cost)}</td></tr>))}
              <tr className="total"><td>Total</td><td /><td className="r">{num(data.units_delivered, 1)}</td><td /><td className="r">{usd(data.allocation.reduce((s: number, a: any) => s + a.cost, 0))}</td></tr></tbody></Table>
          <div className="stat"><Stat label="Mean scenario cost">{usd(data.mean_cost)}</Stat><Stat label="Worst 5% mean">{usd(data.cvar95)}</Stat><Stat label="Price scenarios">{num(data.scenarios)}</Stat></div>
        </>)}
        <Notes items={data?.notes} />
      </Card>
    </div>
  </>);
}

// ---------- lender ----------

const LENDER = { gpus: 1000, hours_per_gpu: 720, utilisation: 0.8, provider_price: 1.5, index: 1.5, fixed_rate: 2.7, hedge: 0.6,
  operating_costs: 650_000, debt_service: 500_000, covenant_dscr: 1.25, opening_value: 25_000_000, annual_depreciation: 0.2, years: 2,
  liquidation_discount: 0.15, loan_balance: 11_000_000 };
const CP = { expected_receipt: 55_480, recovery: 0.4, replacement_cost: 0 };

function Lender() {
  const [f, setF] = useState(LENDER);
  const [cp, setCp] = useState(CP);
  const body = { ...f, exposures: [{ name: "Swap payer", parent: "Dealer group", ...cp }] };
  const { data, error } = useLoad(JSON.stringify(body), () => (valid(f) && valid(cp) ? v2post("lender", body) : Promise.reject(new Error("Enter every value."))));
  const s = (k: keyof typeof LENDER, scale = 1) => (v: number) => setF({ ...f, [k]: v / scale });
  const c = data?.covenant, col = data?.collateral, loss = data?.counterparties[0];
  return (<>
    <h2><span>L1</span> Operator cash flow and the loan covenant</h2>
    <p className="note">A separate view from Maya's: here the GPU operator receives the fixed rate and pays floating. One-month example with stated inputs.</p>
    <div className="grid two">
      <Card kind="assumption">
        <div className="card-head"><Tag kind="assumption" /></div>
        <div className="fields three">
          <Field label="GPUs" value={f.gpus} onChange={s("gpus")} min={1} />
          <Field label="Hours per GPU" value={f.hours_per_gpu} onChange={s("hours_per_gpu")} max={744} />
          <Field label="Utilisation" value={+(f.utilisation * 100).toFixed(4)} onChange={s("utilisation", 100)} suffix="%" />
          <Field label="Rental price" value={f.provider_price} onChange={s("provider_price")} step={0.1} prefix="$" />
          <Field label="Index" value={f.index} onChange={s("index")} step={0.1} prefix="$" />
          <Field label="Fixed rate received" value={f.fixed_rate} onChange={s("fixed_rate")} step={0.1} prefix="$" />
          <Field label="Hedge ratio" value={+(f.hedge * 100).toFixed(4)} onChange={s("hedge", 100)} step={5} suffix="%" />
          <Field label="Operating costs" value={f.operating_costs} onChange={s("operating_costs")} step={10000} prefix="$" />
          <Field label="Debt payment" value={f.debt_service} onChange={s("debt_service")} step={10000} prefix="$" />
          <Field label="Covenant DSCR" value={f.covenant_dscr} onChange={s("covenant_dscr")} step={0.05} suffix="×" />
          <Field label="Opening GPU value" value={f.opening_value} onChange={s("opening_value")} step={500000} prefix="$" />
          <Field label="Depreciation / yr" value={+(f.annual_depreciation * 100).toFixed(4)} onChange={s("annual_depreciation", 100)} suffix="%" />
          <Field label="Years" value={f.years} onChange={s("years")} step={0.5} />
          <Field label="Liquidation discount" value={+(f.liquidation_discount * 100).toFixed(4)} onChange={s("liquidation_discount", 100)} suffix="%" />
          <Field label="Loan balance" value={f.loan_balance} onChange={s("loan_balance")} step={500000} prefix="$" />
        </div>
      </Card>
      <Card kind="">
        {error && <p className="warn">{error}</p>}
        {c && !error && (<>
          <Table><thead><tr><th>Stress month</th><th className="r">Unhedged</th><th className="r">{pct(c.hedged.hedge, 0)} hedged</th></tr></thead><tbody>
            <tr><td>Gross rental revenue</td><td className="r">{usd(c.unhedged.gross_rental_revenue)}</td><td className="r">{usd(c.hedged.gross_rental_revenue)}</td></tr>
            <tr><td>Swap receipt</td><td className="r">{usd(c.unhedged.swap_receipt)}</td><td className="r">{usd(c.hedged.swap_receipt)}</td></tr>
            <tr><td>Cash after operating costs</td><td className="r">{usd(c.unhedged.cash_after_operating_costs)}</td><td className="r">{usd(c.hedged.cash_after_operating_costs)}</td></tr>
            <tr className="total"><td>DSCR</td><td className={"r " + (c.unhedged.headroom < 0 ? "fail" : "ok")}>{c.unhedged.dscr.toFixed(3)}×</td><td className={"r " + (c.hedged.headroom < 0 ? "fail" : "ok")}>{c.hedged.dscr.toFixed(5)}×</td></tr>
            <tr><td>Covenant headroom</td><td className="r">{signed(c.unhedged.headroom)}</td><td className="r">{signed(c.hedged.headroom)}</td></tr>
          </tbody></Table>
          <div className="stat">
            <Stat label="Minimum hedge for covenant">{c.minimum_hedge === null || !c.minimum_hedge_feasible ? "None up to 100%" : pct(c.minimum_hedge_tradable, 2)}</Stat>
            <Stat label="Eligible collateral">{usd(col.eligible_collateral)}</Stat>
            <Stat label="Loan-to-value">{col.ltv === null ? "n/a" : pct(col.ltv, 2)}</Stat>
          </div>
          <Warns items={data.warnings} />
          <Notes items={data.notes} />
        </>)}
      </Card>
    </div>
    <h2><span>L2</span> If the swap counterparty fails</h2>
    <Card kind="assumption">
      <div className="fields three">
        <Field label="Expected swap receipt" value={cp.expected_receipt} onChange={(v) => setCp({ ...cp, expected_receipt: v })} step={1000} prefix="$" />
        <Field label="Recovery" value={+(cp.recovery * 100).toFixed(4)} onChange={(v) => setCp({ ...cp, recovery: v / 100 })} step={5} suffix="%" />
        <Field label="Replacement purchases" value={cp.replacement_cost} onChange={(v) => setCp({ ...cp, replacement_cost: v })} step={1000} prefix="$" />
      </div>
      {loss && !error && <p className="formula">{usd(loss.expected_receipt)} expected − {usd(loss.recovered)} recovered = <b>{usd(loss.missing_cash)}</b> missing cash{loss.replacement_cost > 0 && <> + {usd(loss.replacement_cost)} replacement = <b>{usd(loss.total_shortfall)}</b></>}. The physical invoice remains payable in full.</p>}
    </Card>
  </>);
}

// ---------- analyst ----------

function Analyst({ result }: Props) {
  const [q, setQ] = useState("");
  const [a, setA] = useState<any>(null);
  const [error, setError] = useState("");
  const questions = useLoad("q", () => v2get("analyst/questions"));
  useEffect(() => { setA(null); }, [result?.run_id]);
  const ask = (question: string) => {
    if (!result || !question.trim()) return;
    setQ(question); setError("");
    v2post("analyst", { run_id: result.run_id, question }).then(setA).catch((e) => { setA(null); setError(e.message); });
  };
  return (<>
    <h2><span>A1</span> Ask about this run</h2>
    <Card kind="">
      <p className="note">Read-only. Answers are fixed templates filled from stored metrics of run <code>{result?.run_id ?? "none"}</code>; no language model is involved and no position can be changed.</p>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); ask(q); }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Why did the budget fail?" aria-label="Question" maxLength={300} />
        <button className="primary" disabled={!result}>Ask</button>
      </form>
      <div className="chips">{questions.data?.questions.filter((x: string) => !x.includes("<")).map((x: string) => <button key={x} className="ghost" onClick={() => ask(x)}>{x}</button>)}</div>
      {error && <p className="warn">{error}</p>}
      {a && (<>
        <p className={"answer " + (a.answered ? "" : "refused")}>{a.answer}</p>
        {a.evidence.length > 0 && (<Table><thead><tr><th>Metric ID</th><th className="r">Stored value</th><th>Unit</th></tr></thead>
          <tbody>{a.evidence.map((e: any) => <tr key={e.metric_id}><td><code>{e.metric_id}</code></td><td className="r">{typeof e.value === "number" ? num(e.value, 6) : e.value}</td><td>{e.unit}</td></tr>)}</tbody></Table>)}
        <p className="note">Run {a.run_id} · tools used: {a.tools_used.join(", ") || "none"} · allowed: {a.allowed_tools.join(", ")}</p>
      </>)}
    </Card>
  </>);
}

// ---------- history ----------

const NAMES: Record<string, string> = { floating: "Floating", static_50: "Static 50% swap", static_95: "Static 95% swap", adaptive: "Adaptive swap", cap: "Cap",
  last_price: "Last price (baseline)", ridge: "Ridge regression", boosted_stumps: "Boosted stumps" };

function History() {
  const fc = useLoad("f", () => v2get("forecast"));
  const rp = useLoad("r", () => v2get("replay"));
  const f = fc.data, r = rp.data;
  const chart = useMemo(() => f && ({
    data: [{ type: "scatter", mode: "lines+markers", x: f.panel.map((p: any) => p.date), y: f.panel.map((p: any) => p.price), name: "H100 composite", line: { color: C.swap }, marker: { size: 4 }, connectgaps: false,
      hovertemplate: "%{x}<br>%{y:$.3f}<extra></extra>" },
    ...(f.latest ? [{ type: "scatter", mode: "markers", name: "7-day forecasts", x: Object.keys(f.latest.forecasts).map(() => new Date(new Date(f.latest.date).getTime() + 7 * 864e5).toISOString().slice(0, 10)),
      y: Object.values(f.latest.forecasts).map((v: any) => v.price), text: Object.keys(f.latest.forecasts).map((k) => NAMES[k]), marker: { color: C.cap, size: 9, symbol: "diamond" },
      hovertemplate: "%{text}<br>%{y:$.3f}<extra></extra>" }] : [])] as Plotly.Data[],
    layout: { xaxis: { gridcolor: C.grid }, yaxis: { title: { text: "USD per GPU-hour" }, tickformat: "$.2f", gridcolor: C.grid } } as Partial<Plotly.Layout>,
  }), [f]);
  return (<>
    <h2><span>H1</span> Seven-day forecast against a simple baseline</h2>
    <Status busy={fc.busy && !f} error={fc.error} />
    {f && (<div className="grid two">
      <Card kind="public">
        <div className="card-head"><Tag kind="public" /><span className="meta">{f.days_observed} days observed, {f.days_missing} missing (left blank)</span></div>
        {chart && <Plot data={chart.data} layout={chart.layout} height={280} />}
        <p className="note">Median across providers of each provider's median H100 on-demand rate. Source: <a href={f.source.source_url} target="_blank" rel="noreferrer">{f.source.source_name}</a>, {f.source.licence.split(",")[0]}, commit {f.source.source_commit.slice(0, 8)}.</p>
      </Card>
      <Card kind="simulated">
        <div className="card-head"><b>Walk-forward errors</b>{f.latest && <span className="pill">{f.latest.regime} regime</span>}</div>
        <Table><thead><tr><th>Model</th><th className="r">Mean abs. error</th><th className="r">80% band coverage</th><th className="r">Forecasts</th></tr></thead>
          <tbody>{f.models.map((m: any) => (<tr key={m.model}><td>{NAMES[m.model]}</td><td className="r">{m.mae_usd === null ? "n/a" : usd(m.mae_usd, 4)}</td>
            <td className="r">{m.band_80_coverage === null ? "n/a" : `${pct(m.band_80_coverage, 0)} of ${m.band_forecasts}`}</td><td className="r">{m.forecasts}</td></tr>))}</tbody></Table>
        <p className="formula">{f.verdict}</p>
        <p className="note">Inputs: {f.features.join("; ")}. Each forecast is fitted only on rows whose seven-day outcome was already known. About {f.independent_windows} non-overlapping windows.</p>
        <Warns items={f.limits} />
      </Card>
    </div>)}
    <h2><span>H2</span> What each strategy would have cost</h2>
    <Status busy={rp.busy && !r} error={rp.error} />
    {r && (<Card kind="simulated">
      <div className="card-head"><span className="tag tag-assumption">Counterfactual</span><span className="meta">{r.windows} weekly decisions, {num(r.hours_per_week)} GPU-hours each</span></div>
      <Table><thead><tr><th>Strategy</th><th className="r">Cumulative cost</th><th className="r">Worst week</th><th className="r">Hedge effectiveness</th></tr></thead>
        <tbody>{r.summary.map((s: any) => (<tr key={s.strategy}><td>{NAMES[s.strategy]}</td><td className="r">{usd(s.cumulative_cost)}</td><td className="r">{usd(s.worst_week)}</td>
          <td className="r">{s.hedge_effectiveness === null ? "n/a" : pct(s.hedge_effectiveness, 1)}</td></tr>))}</tbody></Table>
      <p className="note">Hedge effectiveness = 1 − variance of hedged cost ÷ variance of floating cost over the same weeks. A negative value means the hedge made weekly cost more variable in this sample.</p>
      <h4>Decision ledger</h4>
      <Table className="ledger"><thead><tr><th>Decision date</th><th>Regime</th><th className="r">Strike (price that day)</th><th className="r">Realised 7-day average</th><th className="r">Adaptive ratio</th><th className="r">Floating</th><th className="r">95% swap</th><th className="r">Cap</th></tr></thead>
        <tbody>{r.ledger.map((l: any) => (<tr key={l.decision_date}><td>{l.decision_date}</td><td>{l.regime}</td><td className="r">{usd(l.strike, 3)}</td><td className="r">{usd(l.realised_average, 3)}</td>
          <td className="r">{pct(l.adaptive_ratio, 0)}</td><td className="r">{usd(l.floating)}</td><td className="r">{usd(l.static_95)}</td><td className="r">{usd(l.cap)}</td></tr>))}</tbody></Table>
      <Warns items={r.counterfactual} />
    </Card>)}
  </>);
}

export default function Labs({ tab, ...p }: Props & { tab: TabId }) {
  switch (tab) {
    case "stress": return <Stress {...p} />;
    case "site": return <Site />;
    case "ops": return <Ops />;
    case "options": return <Options {...p} />;
    case "portfolio": return <Portfolio />;
    case "lender": return <Lender />;
    case "analyst": return <Analyst {...p} />;
    case "history": return <History />;
    default: return null;
  }
}
