"""WP15 results table: attack runs next to their control runs.

    python3 -m analysis.security RUN_DIR [RUN_DIR ...]

Runs of the same scenario name are averaged over seeds. SOS reach counts only
genuine beacons (those with an SOS_STATE event), so the flooder's own beacons
do not inflate it; they are reported separately.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from analysis.metrics import compute_run_metrics, load_manifest, merge_run_logs
from lifeline.__main__ import identity_for

COLUMNS = ("Delivery", "Med lat (s)", "P95 lat (s)", "SOS reach", "Flood reach",
           "Total TX", "Max load", "Rate-limit drops")


def run_row(run_dir: Path) -> tuple[str, dict[str, float | None]]:
    manifest = load_manifest(run_dir)
    metrics = compute_run_metrics(run_dir)
    events = merge_run_logs(run_dir)
    genuine = {e["mid"] for e in events if e["event"] == "SOS_STATE" and e["status"] == "active"}
    reach: dict[str, set[str]] = defaultdict(set)
    for e in events:
        if e["event"] == "DELIVER" and e["type"] == "SOS":
            reach[e["mid"]].add(e["node"])

    flood_reach = None
    flooder = manifest.get("plan_params", {}).get("flooder")
    if flooder:
        sender = identity_for(int(manifest["seed"]), flooder).node_id.hex()
        mids = {e["mid"] for e in events
                if e["event"] == "TX" and e["type"] == "SOS" and e["sender"] == sender}
        flood_reach = sum(len(reach.get(m, ())) for m in mids) / len(mids) if mids else None

    values = (
        metrics.text_delivery_ratio,
        metrics.latency_median_s,
        metrics.latency_p95_s,
        sum(len(reach.get(m, ())) for m in genuine) / len(genuine) if genuine else None,
        flood_reach,
        metrics.total_tx,
        metrics.max_per_node_load,
        metrics.drop_counts.get("RATE_LIMIT", 0),
    )
    return f"{manifest['scenario']} ({manifest['variant']})", dict(zip(COLUMNS, values))


def table(run_dirs: list[Path]) -> str:
    groups: dict[str, list[dict]] = defaultdict(list)
    for run_dir in run_dirs:
        name, row = run_row(run_dir)
        groups[name].append(row)

    lines = ["| Run | Seeds | " + " | ".join(COLUMNS) + " |", "|---" * (len(COLUMNS) + 2) + "|"]
    for name, rows in sorted(groups.items()):
        cells = []
        for column in COLUMNS:
            values = [r[column] for r in rows if r[column] is not None]
            cells.append(f"{sum(values) / len(values):.3g}" if values else "n/a")
        lines.append(f"| {name} | {len(rows)} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m analysis.security")
    p.add_argument("run_dirs", nargs="+", type=Path)
    print(table(p.parse_args(argv).run_dirs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
