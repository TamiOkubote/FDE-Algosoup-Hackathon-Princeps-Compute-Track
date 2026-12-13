export interface Inputs {
  gpu_count: number;
  hours_per_month: number;
  months: number;
  budget_usd: number;
  strike: number;
  max_breach: number;
  seeds: number[];
  paths: number;
  sigma: number;
  basis: number;
  demand: number;
  cap_premium_per_hour: number;
  start_price?: number | null;
  snapshot_id?: string | null;
}

export interface Metrics {
  ratio?: number;
  mean_cost: number;
  var95: number;
  cvar95: number;
  breaches: number;
  breach_rate: number;
  breach_se: number;
  breach_ci95: [number, number];
}

export interface CapMetrics extends Metrics {
  premium: number;
  mean_payout: number;
  mean_payout_se: number;
}

export interface PathPoint {
  path: number;
  average_index: number;
  invoice: number;
  swap: number;
  call: number;
}

export interface Analysis {
  run_id: string;
  model_version: string;
  resolved_inputs: Inputs & { start_price: number; long_run_price: number; kappa: number };
  snapshot: { snapshot_id: string; sha256: string; observed_at: string; stale: boolean } | null;
  scenario_mode: boolean;
  planned_hours: number;
  baseline_cost: number;
  candidate_ratios: number[];
  per_seed: Record<string, Metrics[]>;
  cap: Record<string, CapMetrics>;
  scenario_swap_rate: Record<string, { par_rate: number; forward_curve: number[] }>;
  selected_ratio: number | null;
  selection: { reason?: string; closest_ratio?: number; closest_breach_rate?: number; gap?: number };
  display_ratio: number;
  stress_tests: { scenario: string; interpretation: string; breach_at_90: number | null; first_passing_ratio: number | null }[];
  histogram: { seed: number; edges: number[]; swap: Record<string, number[]>; cap: number[]; beyond: { swap: Record<string, number>; cap: number } };
  path_sample: { seed: number; paths: PathPoint[] };
  calculation_examples: { label: string; formula: string; value: number }[];
  warnings: string[];
  assumptions: string[];
}

export interface Offer {
  provider: string;
  gpu: string;
  usd_per_gpu_hour: number;
  quoted_price: number;
  quoted_unit: string;
  kind: string | null;
  node_gpus: number | null;
  instance: string | null;
  availability: string | null;
  source_url: string | null;
  source_quote: string | null;
  fetched_at: string | null;
  provider_stale: boolean;
}

export interface Snapshot {
  snapshot_id: string;
  source_name: string;
  source_url: string;
  licence: string;
  retrieved_at: string | null;
  observed_at: string;
  sha256: string;
  offer_count: number;
  rejected_count: number;
  age_hours: number;
  stale: boolean;
  gpu: string;
  node_gpus: number;
  selected: Offer | null;
  node_hour_price: number | null;
  comparables: Offer[];
  composite: { usd_per_gpu_hour: number | null; contributors: number; min: number | null; max: number | null; missing_fixing: boolean; rule: string };
  reservations: { source_name: string; source_url: string; retrieved_at: string; note: string; rows: { plan: string; duration: string; gpu_count: string; usd_per_gpu_hour: number | null }[] } | null;
  warnings: string[];
  refresh_failed: boolean;
}

export interface LedgerRow {
  month: number;
  planned_hours: number;
  billed_hours: number;
  reference_rate: number;
  provider_price: number;
  gross_invoice: number;
  settlement: number;
  net_cost: number;
}

export interface Ledger {
  seed: number;
  path: number;
  hedge_ratio: number;
  rows: LedgerRow[];
  totals: { billed_hours: number; gross_invoice: number; settlement: number; net_cost: number };
  annual_cost: number;
  reconciliation_difference: number;
  decomposition: { fixed_cost: number; unmatched_volume: number; provider_spread: number };
  cap_payout: number;
  average_index: number;
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : body.detail.map((d: any) => `${d.loc?.slice(1).join(".")}: ${d.msg}`).join("; ");
    } catch {}
    throw new Error(detail);
  }
  return res.headers.get("content-type")?.includes("json") ? res.json() : (res.text() as any);
}

const post = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const getSnapshot = (refresh = false) => call<Snapshot>(`/v1/snapshots/latest?gpu=H100&node_gpus=8${refresh ? "&refresh=true" : ""}`);
export const runAnalysis = (inputs: Inputs) => call<Analysis>("/v1/analysis", post(inputs));
export const getLedger = (inputs: Inputs, seed: number, path: number, hedge_ratio: number) =>
  call<Ledger>("/v1/ledger", post({ ...inputs, seed, path, hedge_ratio }));
export const getLedgerCsv = (inputs: Inputs, seed: number, path: number, hedge_ratio: number) =>
  call<string>("/v1/ledger.csv", post({ ...inputs, seed, path, hedge_ratio }));

// ComputeShield 2.0. Responses are rendered directly, so they are typed loosely.
export const v2post = <T = any>(path: string, body: unknown) => call<T>(`/v2/${path}`, post(body));
export const v2get = <T = any>(path: string) => call<T>(`/v2/${path}`);
