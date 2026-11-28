"""Metrics pipeline (WP10): merges per-node JSONL logs and computes all 6 C3/architecture metrics."""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class RunMetrics:
    run_dir: str
    scenario: str
    variant: str
    seed: int
    texts_sent: int
    texts_acked: int
    texts_delivered: int
    text_delivery_ratio: float
    latency_median_s: Optional[float]
    latency_p95_s: Optional[float]
    total_tx: int
    overhead: Optional[float]
    hops_over_1km_count: int
    hops_over_1km_median: Optional[float]
    hops_over_1km_mean: Optional[float]
    hops_over_1km_values: list[int] = field(default_factory=list)
    sos_beacons_count: int = 0
    sos_max_reach_nodes: int = 0
    sos_mean_reach_nodes: Optional[float] = None
    sos_median_reach_time_s: Optional[float] = None
    sos_per_beacon: dict[str, dict[str, Any]] = field(default_factory=dict)
    max_per_node_load: int = 0
    max_load_node: Optional[str] = None
    drop_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def percentile(sorted_vals: list[float], pct: float) -> Optional[float]:
    """Explicit linear-interpolation percentile over a pre-sorted list."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return float(sorted_vals[0])
    idx = (n - 1) * (pct / 100.0)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = idx - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def merge_run_logs(run_dir: str | Path) -> list[dict[str, Any]]:
    """
    Reads all per-node *.jsonl files in ``run_dir`` (skipping positions.jsonl and merged.jsonl),
    and returns all event records sorted deterministically by (t, node, line_index).
    """
    rundir = Path(run_dir)
    records: list[tuple[float, str, int, dict[str, Any]]] = []
    seq_idx = 0

    for path in sorted(rundir.glob("*.jsonl")):
        if path.name in ("positions.jsonl", "merged.jsonl"):
            continue
        with path.open("r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                t = float(obj["t"])
                node = str(obj["node"])
                records.append((t, node, seq_idx, obj))
                seq_idx += 1

    records.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in records]


def load_positions(run_dir: str | Path) -> dict[str, list[tuple[float, float, float]]]:
    """Loads positions.jsonl into node -> sorted list of (t, x, y)."""
    pos_path = Path(run_dir) / "positions.jsonl"
    if not pos_path.exists():
        return {}

    by_node: dict[str, list[tuple[float, float, float]]] = {}
    with pos_path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            row = json.loads(line)
            node = str(row["node"])
            entry = (float(row["t"]), float(row["x"]), float(row["y"]))
            by_node.setdefault(node, []).append(entry)

    for samples in by_node.values():
        samples.sort(key=lambda item: item[0])
    return by_node


def position_at_time(
    positions: dict[str, list[tuple[float, float, float]]],
    node: str,
    t: float,
) -> Optional[tuple[float, float]]:
    """Returns linearly interpolated (x, y) for ``node`` at monotonic time ``t``."""
    samples = positions.get(node)
    if not samples:
        return None
    if t <= samples[0][0]:
        return (samples[0][1], samples[0][2])
    if t >= samples[-1][0]:
        return (samples[-1][1], samples[-1][2])

    times = [s[0] for s in samples]
    hi = bisect.bisect_left(times, t)
    lo = hi - 1
    t0, x0, y0 = samples[lo]
    t1, x1, y1 = samples[hi]
    if t1 == t0:
        return (x0, y0)
    alpha = (t - t0) / (t1 - t0)
    return (x0 + alpha * (x1 - x0), y0 + alpha * (y1 - y0))


def load_manifest(run_dir: str | Path) -> dict[str, Any]:
    manifest_path = Path(run_dir) / "manifest.json"
    if not manifest_path.exists():
        return {}
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def compute_run_metrics(run_dir: str | Path) -> RunMetrics:
    """Computes all 6 Architecture Section 7 metrics from a single run directory."""
    rundir = Path(run_dir)
    manifest = load_manifest(rundir)
    events = merge_run_logs(rundir)
    positions = load_positions(rundir)

    scenario = str(manifest.get("scenario", rundir.name))
    variant = str(manifest.get("variant", "unknown"))
    seed = int(manifest.get("seed", 0))

    text_sends: dict[str, dict[str, Any]] = {}
    ack_rxs: dict[str, float] = {}
    text_delivers: dict[str, dict[str, Any]] = {}
    first_tx_ttl: dict[str, int] = {}
    first_rx_ttl: dict[tuple[str, str], int] = {}

    sos_origins: dict[str, float] = {}
    sos_delivers: dict[str, dict[str, float]] = {}

    total_tx = 0
    tx_per_node: dict[str, int] = {}
    drop_counts: dict[str, int] = {}

    for ev in events:
        kind = ev.get("event")
        node = str(ev["node"])
        t = float(ev["t"])

        if kind == "TX":
            total_tx += 1
            tx_per_node[node] = tx_per_node.get(node, 0) + 1
            mid = str(ev["mid"])
            if mid not in first_tx_ttl:
                first_tx_ttl[mid] = int(ev["ttl"])
            if ev.get("type") == "SOS" and mid not in sos_origins:
                sos_origins[mid] = t

        elif kind == "RX":
            mid = str(ev["mid"])
            if (mid, node) not in first_rx_ttl:
                first_rx_ttl[(mid, node)] = int(ev["ttl"])

        elif kind == "DROP":
            reason = str(ev.get("reason", "UNKNOWN"))
            drop_counts[reason] = drop_counts.get(reason, 0) + 1

        elif kind == "TEXT_SEND":
            mid = str(ev["mid"])
            if mid not in text_sends:
                text_sends[mid] = {
                    "t": t,
                    "node": node,
                    "recipient": str(ev["recipient"]),
                    "size": int(ev["size"]),
                }

        elif kind == "ACK_RX":
            mid = str(ev["mid"])
            if mid not in ack_rxs:
                ack_rxs[mid] = t

        elif kind == "DELIVER":
            mid = str(ev["mid"])
            msg_type = ev.get("type")
            if msg_type == "TEXT":
                if mid not in text_delivers:
                    text_delivers[mid] = {"t": t, "node": node}
            elif msg_type == "SOS":
                per_node = sos_delivers.setdefault(mid, {})
                if node not in per_node:
                    per_node[node] = t

        elif kind == "SOS_STATE":
            mid = str(ev["mid"])
            if ev.get("status") == "active" and mid not in sos_origins:
                sos_origins[mid] = t

    # 1. Text delivery ratio (texts sent vs texts with ACK received at sender)
    texts_sent = len(text_sends)
    texts_acked = sum(1 for mid in text_sends if mid in ack_rxs)
    text_delivery_ratio = (texts_acked / texts_sent) if texts_sent > 0 else 0.0

    # 2. Latency (median, 95th percentile): send time to deliver time at recipient
    latencies: list[float] = []
    for mid, send_info in text_sends.items():
        if mid in text_delivers:
            dt = text_delivers[mid]["t"] - send_info["t"]
            if dt >= 0.0:
                latencies.append(dt)
    latencies.sort()
    latency_median_s = percentile(latencies, 50.0)
    latency_p95_s = percentile(latencies, 95.0)

    # 3. Overhead: total transmit events divided by delivered texts
    texts_delivered = sum(1 for mid in text_sends if mid in text_delivers)
    overhead = (total_tx / texts_delivered) if texts_delivered > 0 else None

    # 4. Hop count over 1 km: path length of deliveries between endpoints > 1000 m apart
    hops_over_1km: list[int] = []
    for mid, send_info in text_sends.items():
        if mid not in text_delivers:
            continue
        recip_node = text_delivers[mid]["node"]
        # positions.jsonl counts from run start; log times are the monotonic clock
        run_t = send_info["t"] - float(manifest.get("t0_monotonic", 0.0))
        pos_s = position_at_time(positions, send_info["node"], run_t)
        pos_r = position_at_time(positions, recip_node, run_t)
        if pos_s is None or pos_r is None:
            continue
        dist_m = math.hypot(pos_s[0] - pos_r[0], pos_s[1] - pos_r[1])
        if dist_m <= 1000.0:
            continue
        origin_ttl = first_tx_ttl.get(mid)
        rx_ttl = first_rx_ttl.get((mid, recip_node))
        if origin_ttl is not None and rx_ttl is not None:
            hops = max(1, (origin_ttl - rx_ttl) + 1)
            hops_over_1km.append(hops)

    hops_sorted = sorted(float(h) for h in hops_over_1km)
    hops_over_1km_median = percentile(hops_sorted, 50.0)
    hops_over_1km_mean = (
        (sum(hops_over_1km) / len(hops_over_1km)) if hops_over_1km else None
    )

    # 5. SOS reach and time: distinct nodes with DELIVER for a beacon, and when
    all_sos_mids = sorted(set(sos_origins.keys()) | set(sos_delivers.keys()))
    sos_per_beacon: dict[str, dict[str, Any]] = {}
    reach_counts: list[int] = []
    all_sos_delays: list[float] = []

    for mid in all_sos_mids:
        origin_t = sos_origins.get(mid)
        node_times = sos_delivers.get(mid, {})
        reach = len(node_times)
        reach_counts.append(reach)

        delays: dict[str, float] = {}
        for dnode, dt_abs in sorted(node_times.items()):
            if origin_t is not None and dt_abs >= origin_t:
                rel = dt_abs - origin_t
                delays[dnode] = rel
                all_sos_delays.append(rel)

        sos_per_beacon[mid] = {
            "origin_t": origin_t,
            "reach_nodes": reach,
            "deliver_times_abs": dict(sorted(node_times.items())),
            "deliver_delays_s": delays,
        }

    all_sos_delays.sort()
    sos_max_reach = max(reach_counts) if reach_counts else 0
    sos_mean_reach = (sum(reach_counts) / len(reach_counts)) if reach_counts else None
    sos_median_time = percentile(all_sos_delays, 50.0)

    # 6. Maximum per-node load: largest transmit count on any single node
    max_load_node: Optional[str] = None
    max_per_node_load = 0
    for n, count in sorted(tx_per_node.items()):
        if count > max_per_node_load:
            max_per_node_load = count
            max_load_node = n

    return RunMetrics(
        run_dir=str(rundir),
        scenario=scenario,
        variant=variant,
        seed=seed,
        texts_sent=texts_sent,
        texts_acked=texts_acked,
        texts_delivered=texts_delivered,
        text_delivery_ratio=text_delivery_ratio,
        latency_median_s=latency_median_s,
        latency_p95_s=latency_p95_s,
        total_tx=total_tx,
        overhead=overhead,
        hops_over_1km_count=len(hops_over_1km),
        hops_over_1km_median=hops_over_1km_median,
        hops_over_1km_mean=hops_over_1km_mean,
        hops_over_1km_values=hops_over_1km,
        sos_beacons_count=len(all_sos_mids),
        sos_max_reach_nodes=sos_max_reach,
        sos_mean_reach_nodes=sos_mean_reach,
        sos_median_reach_time_s=sos_median_time,
        sos_per_beacon=sos_per_beacon,
        max_per_node_load=max_per_node_load,
        max_load_node=max_load_node,
        drop_counts=drop_counts,
    )


def aggregate_by_condition(runs: list[RunMetrics]) -> list[dict[str, Any]]:
    """Groups RunMetrics by (scenario, variant) and computes mean metrics across seeds."""
    groups: dict[tuple[str, str], list[RunMetrics]] = {}
    for rm in runs:
        groups.setdefault((rm.scenario, rm.variant), []).append(rm)

    def _mean(vals: list[Optional[float]]) -> Optional[float]:
        valid = [float(v) for v in vals if v is not None]
        return (sum(valid) / len(valid)) if valid else None

    rows: list[dict[str, Any]] = []
    for (scenario, variant), items in sorted(groups.items()):
        rows.append(
            {
                "scenario": scenario,
                "variant": variant,
                "runs": len(items),
                "delivery_ratio": _mean([r.text_delivery_ratio for r in items]),
                "latency_median_s": _mean([r.latency_median_s for r in items]),
                "latency_p95_s": _mean([r.latency_p95_s for r in items]),
                "overhead": _mean([r.overhead for r in items]),
                "hops_over_1km_mean": _mean([r.hops_over_1km_mean for r in items]),
                "sos_mean_reach_nodes": _mean([r.sos_mean_reach_nodes for r in items]),
                "sos_median_reach_time_s": _mean([r.sos_median_reach_time_s for r in items]),
                "max_per_node_load": _mean([float(r.max_per_node_load) for r in items]),
            }
        )
    return rows


def format_summary_table(rows: list[dict[str, Any]]) -> str:
    """Formats aggregated condition/variant rows into a clean Markdown table."""
    headers = [
        "Scenario",
        "Variant",
        "Runs",
        "Delivery",
        "Med Lat(s)",
        "P95 Lat(s)",
        "Overhead",
        "Hops>1km",
        "SOS Reach",
        "Max Load",
    ]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]

    def _fmt(val: Optional[float], decimals: int = 2) -> str:
        return "N/A" if val is None else f"{val:.{decimals}f}"

    for r in rows:
        lines.append(
            "| "
            + " | ".join(
                [
                    str(r["scenario"]),
                    str(r["variant"]),
                    str(r["runs"]),
                    _fmt(r["delivery_ratio"], 3),
                    _fmt(r["latency_median_s"]),
                    _fmt(r["latency_p95_s"]),
                    _fmt(r["overhead"]),
                    _fmt(r["hops_over_1km_mean"]),
                    _fmt(r["sos_mean_reach_nodes"], 1),
                    _fmt(r["max_per_node_load"], 1),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def write_summary_csv(rows: list[dict[str, Any]], out_path: str | Path) -> None:
    if not rows:
        return
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compute Lifeline WP10 metrics from run directories.")
    parser.add_argument("run_dirs", nargs="+", type=Path, help="One or more run directories")
    parser.add_argument("--json-out", type=Path, default=None, help="Write per-run metrics JSON")
    parser.add_argument("--csv-out", type=Path, default=None, help="Write condition summary CSV")
    args = parser.parse_args(argv)

    run_metrics = [compute_run_metrics(d) for d in args.run_dirs]
    summary_rows = aggregate_by_condition(run_metrics)

    print(format_summary_table(summary_rows))

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "runs": [rm.to_dict() for rm in run_metrics],
            "summary": summary_rows,
        }
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.csv_out is not None:
        write_summary_csv(summary_rows, args.csv_out)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
