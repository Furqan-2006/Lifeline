"""Plotting pipeline (WP10): generates static comparison charts from RunMetrics."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

import matplotlib

matplotlib.use("Agg")  # Headless-safe backend for Linux/SSH without X11
import matplotlib.pyplot as plt

from analysis.metrics import RunMetrics, aggregate_by_condition, compute_run_metrics


def _grouped_bar_chart(
    rows: list[dict],
    metric_key: str,
    title: str,
    ylabel: str,
    out_path: Path,
    ylim: Optional[tuple[float, float]] = None,
) -> Path:
    scenarios = sorted({r["scenario"] for r in rows})
    lookup = {(r["scenario"], r["variant"]): r.get(metric_key) for r in rows}

    relay_vals = [float(lookup.get((s, "relay")) or 0.0) for s in scenarios]
    base_vals = [float(lookup.get((s, "baseline")) or 0.0) for s in scenarios]

    x = list(range(len(scenarios)))
    width = 0.35

    fig, ax = plt.subplots(figsize=(8, 4.5))
    bars_r = ax.bar([i - width / 2 for i in x], relay_vals, width, label="Relay")
    bars_b = ax.bar([i + width / 2 for i in x], base_vals, width, label="Baseline")

    for bars, variant in ((bars_r, "relay"), (bars_b, "baseline")):
        for idx, bar in enumerate(bars):
            raw_val = lookup.get((scenarios[idx], variant))
            label = "N/A" if raw_val is None else f"{raw_val:.2f}"
            ax.annotate(
                label,
                xy=(bar.get_x() + bar.get_width() / 2, bar.get_height()),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8,
            )

    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.set_xticks(x)
    ax.set_xticklabels(scenarios, rotation=15, ha="right")
    if ylim is not None:
        ax.set_ylim(*ylim)
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.4)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def plot_sos_reach_curve(run_metrics: list[RunMetrics], out_path: Path) -> Path:
    """Plots cumulative distinct nodes reached over time for SOS beacons."""
    fig, ax = plt.subplots(figsize=(8, 4.5))
    plotted = False

    for rm in run_metrics:
        for mid, info in rm.sos_per_beacon.items():
            delays = sorted(info.get("deliver_delays_s", {}).values())
            if not delays:
                continue
            xs = [0.0] + delays
            ys = [0] + list(range(1, len(delays) + 1))
            label = f"{rm.scenario} ({rm.variant}, s{rm.seed}, {mid[:6]})"
            ax.step(xs, ys, where="post", label=label)
            plotted = True

    ax.set_title("SOS Reach Over Time")
    ax.set_xlabel("Time Since SOS Origin (s)")
    ax.set_ylabel("Distinct Nodes Reached")
    ax.grid(True, linestyle="--", alpha=0.4)
    if plotted:
        ax.legend(fontsize=7)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def generate_all_plots(run_metrics: list[RunMetrics], out_dir: str | Path) -> list[Path]:
    """Generates the full WP10/WP14 suite of static PNG plots."""
    out = Path(out_dir)
    rows = aggregate_by_condition(run_metrics)
    if not rows:
        return []

    return [
        _grouped_bar_chart(
            rows,
            "delivery_ratio",
            "Text Delivery Ratio: Relay vs. Baseline",
            "Delivery Ratio (0 - 1)",
            out / "delivery_ratio.png",
            ylim=(0.0, 1.15),
        ),
        _grouped_bar_chart(
            rows,
            "latency_median_s",
            "Median End-to-End Text Latency",
            "Latency (s)",
            out / "latency_median.png",
        ),
        _grouped_bar_chart(
            rows,
            "latency_p95_s",
            "95th Percentile End-to-End Text Latency",
            "Latency (s)",
            out / "latency_p95.png",
        ),
        _grouped_bar_chart(
            rows,
            "overhead",
            "Transmission Overhead (Total TX / Delivered Texts)",
            "TX per Delivered Text",
            out / "overhead.png",
        ),
        _grouped_bar_chart(
            rows,
            "max_per_node_load",
            "Maximum Per-Node Transmit Load",
            "Max TX Count on Any Single Node",
            out / "max_node_load.png",
        ),
        plot_sos_reach_curve(run_metrics, out / "sos_reach_curve.png"),
    ]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate WP10 plots from run directories.")
    parser.add_argument("run_dirs", nargs="+", type=Path, help="One or more run directories")
    parser.add_argument("--out-dir", type=Path, default=Path("plots"), help="Output directory for PNGs")
    args = parser.parse_args(argv)

    metrics = [compute_run_metrics(d) for d in args.run_dirs]
    generated = generate_all_plots(metrics, args.out_dir)
    for path in generated:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
