"""Build the H100 daily panel from the public GPU Rental Prices snapshot mirror.

Usage: python scripts/build_history.py /path/to/gpu-rental-prices (a clone of
https://github.com/adriannutiu/gpu-rental-prices). Each day is read on its own; missing days stay missing.
"""

import csv
import json
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from computeshield import market  # noqa: E402

src = Path(sys.argv[1])
out = Path(__file__).resolve().parent.parent / "data" / "history"
rows = []
for path in sorted((src / "data" / "snapshots").glob("*.json")):
    raw = json.loads(path.read_text())
    offers, _ = market.parse_offers(raw)
    comp = market.composite(offers, "H100")
    medians = sorted(comp["provider_medians"].values())
    quartiles = statistics.quantiles(medians, n=4) if len(medians) >= 2 else [None, None, None]
    lam = [o["usd_per_gpu_hour"] for o in offers if o["provider"] == "lambda" and market._family(o["gpu"]) == "h100"
           and o["kind"] == "on-demand" and o["node_gpus"] == 8]
    rows.append({"date": raw["date"], "composite": comp["usd_per_gpu_hour"], "contributors": comp["contributors"],
                 "min": comp["min"], "max": comp["max"], "q1": quartiles[0], "q3": quartiles[2],
                 "lambda_8x": min(lam) if lam else None})
with (out / "h100_panel.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
commit = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
(out / "h100_panel.meta.json").write_text(json.dumps({
    "source_name": "GPU Rental Prices daily snapshots",
    "source_url": "https://github.com/adriannutiu/gpu-rental-prices",
    "source_commit": commit,
    "licence": market.LICENCE,
    "first_date": rows[0]["date"], "last_date": rows[-1]["date"], "days": len(rows),
    "series": "H100 80 GB on-demand: median per provider, then median across providers (same rule as the live composite). "
              "lambda_8x is Lambda's 8-GPU H100 on-demand rate.",
}, indent=2) + "\n")
print(len(rows), rows[0], rows[-1])
