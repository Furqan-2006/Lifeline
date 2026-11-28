import json
from pathlib import Path

from analysis.metrics import aggregate_by_condition, compute_run_metrics, format_summary_table, merge_run_logs
from analysis.plots import generate_all_plots
from lifeline.runtime.logschema import assert_valid_log


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    lines = [json.dumps(r) for r in rows]
    assert_valid_log(lines)  # Validates every synthetic log against M3's C3 schema!
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_wp10_synthetic_logs_all_six_metrics(tmp_path: Path):
    run_dir = tmp_path / "loss05_relay_s1"
    run_dir.mkdir()

    # Manifest
    (run_dir / "manifest.json").write_text(
        json.dumps({"scenario": "loss05", "variant": "relay", "seed": 1}),
        encoding="utf-8",
    )

    # Positions: n01 at (0,0), n02 at (500,0), n03 at (900,0), n04 at (1200,0)
    # Distance n01 <-> n04 = 1200 m (> 1 km). Distance n01 <-> n02 = 500 m (< 1 km).
    pos_rows = [
        {"t": 0.0, "node": "n01", "x": 0.0, "y": 0.0},
        {"t": 0.0, "node": "n02", "x": 500.0, "y": 0.0},
        {"t": 0.0, "node": "n03", "x": 900.0, "y": 0.0},
        {"t": 0.0, "node": "n04", "x": 1200.0, "y": 0.0},
        {"t": 10.0, "node": "n01", "x": 0.0, "y": 0.0},
        {"t": 10.0, "node": "n02", "x": 500.0, "y": 0.0},
        {"t": 10.0, "node": "n03", "x": 900.0, "y": 0.0},
        {"t": 10.0, "node": "n04", "x": 1200.0, "y": 0.0},
    ]
    (run_dir / "positions.jsonl").write_text(
        "\n".join(json.dumps(r) for r in pos_rows) + "\n", encoding="utf-8"
    )

    id_n01 = "01" * 16
    id_n02 = "02" * 16
    id_n04 = "04" * 16
    mid_t1 = "aa" * 8  # 3-hop text n01 -> n02 -> n03 -> n04 (> 1 km), ACKed
    mid_t2 = "bb" * 8  # 1-hop text n01 -> n02 (500 m), delivered, NO ACK
    mid_sos = "cc" * 8  # SOS from n01 reaching n02, n03, n04

    _write_jsonl(
        run_dir / "n01.jsonl",
        [
            {"t": 1.0, "node": "n01", "event": "SOS_STATE", "mid": mid_sos, "status": "active"},
            {"t": 1.0, "node": "n01", "event": "TX", "mid": mid_sos, "type": "SOS", "sender": id_n01, "ttl": 16, "size": 70},
            {"t": 2.0, "node": "n01", "event": "TEXT_SEND", "mid": mid_t1, "recipient": id_n04, "size": 40},
            {"t": 2.0, "node": "n01", "event": "TX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 16, "size": 149},
            {"t": 5.0, "node": "n01", "event": "ACK_RX", "mid": mid_t1},
            {"t": 6.0, "node": "n01", "event": "TEXT_SEND", "mid": mid_t2, "recipient": id_n02, "size": 20},
            {"t": 6.0, "node": "n01", "event": "TX", "mid": mid_t2, "type": "TEXT", "sender": id_n01, "ttl": 16, "size": 129},
        ],
    )
    _write_jsonl(
        run_dir / "n02.jsonl",
        [
            {"t": 1.2, "node": "n02", "event": "RX", "mid": mid_sos, "type": "SOS", "sender": id_n01, "ttl": 16, "size": 70, "tx": "10.0.0.1"},
            {"t": 1.2, "node": "n02", "event": "DELIVER", "mid": mid_sos, "type": "SOS", "sender": id_n01},
            {"t": 1.3, "node": "n02", "event": "TX", "mid": mid_sos, "type": "SOS", "sender": id_n01, "ttl": 15, "size": 70},
            {"t": 2.1, "node": "n02", "event": "RX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 16, "size": 149, "tx": "10.0.0.1"},
            {"t": 2.2, "node": "n02", "event": "TX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 15, "size": 149},
            {"t": 6.1, "node": "n02", "event": "RX", "mid": mid_t2, "type": "TEXT", "sender": id_n01, "ttl": 16, "size": 129, "tx": "10.0.0.1"},
            {"t": 6.1, "node": "n02", "event": "DELIVER", "mid": mid_t2, "type": "TEXT", "sender": id_n01},
        ],
    )
    _write_jsonl(
        run_dir / "n03.jsonl",
        [
            {"t": 1.5, "node": "n03", "event": "RX", "mid": mid_sos, "type": "SOS", "sender": id_n01, "ttl": 15, "size": 70, "tx": "10.0.0.2"},
            {"t": 1.5, "node": "n03", "event": "DELIVER", "mid": mid_sos, "type": "SOS", "sender": id_n01},
            {"t": 2.5, "node": "n03", "event": "RX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 15, "size": 149, "tx": "10.0.0.2"},
            {"t": 2.6, "node": "n03", "event": "TX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 14, "size": 149},
        ],
    )
    _write_jsonl(
        run_dir / "n04.jsonl",
        [
            {"t": 1.9, "node": "n04", "event": "RX", "mid": mid_sos, "type": "SOS", "sender": id_n01, "ttl": 15, "size": 70, "tx": "10.0.0.2"},
            {"t": 1.9, "node": "n04", "event": "DELIVER", "mid": mid_sos, "type": "SOS", "sender": id_n01},
            {"t": 3.0, "node": "n04", "event": "RX", "mid": mid_t1, "type": "TEXT", "sender": id_n01, "ttl": 14, "size": 149, "tx": "10.0.0.3"},
            {"t": 3.0, "node": "n04", "event": "DELIVER", "mid": mid_t1, "type": "TEXT", "sender": id_n01},
        ],
    )

    merged = merge_run_logs(run_dir)
    assert [e["t"] for e in merged] == sorted(e["t"] for e in merged)

    m = compute_run_metrics(run_dir)
    # 1. Delivery ratio: 1 ACKed / 2 sent = 0.5
    assert m.texts_sent == 2
    assert m.texts_acked == 1
    assert m.text_delivery_ratio == 0.5

    # 2. Latencies: t1 = 3.0 - 2.0 = 1.0s, t2 = 6.1 - 6.0 = 0.1s -> sorted [0.1, 1.0]
    assert abs(m.latency_median_s - 0.55) < 1e-6
    assert abs(m.latency_p95_s - (0.1 + 0.95 * 0.9)) < 1e-6

    # 3. Overhead: total TX = 3 (n01) + 2 (n02) + 1 (n03) + 0 (n04) = 6; delivered texts = 2 -> 3.0
    assert m.total_tx == 6
    assert m.texts_delivered == 2
    assert m.overhead == 3.0

    # 4. Hop count > 1 km: only mid_t1 (1200 m) qualifies -> (16 - 14) + 1 = 3 hops
    assert m.hops_over_1km_count == 1
    assert m.hops_over_1km_values == [3]
    assert m.hops_over_1km_mean == 3.0

    # 5. SOS reach and time: 3 distinct nodes (n02 at +0.2s, n03 at +0.5s, n04 at +0.9s)
    assert m.sos_max_reach_nodes == 3
    assert abs(m.sos_median_reach_time_s - 0.5) < 1e-6

    # 6. Max per-node load: n01 transmitted 3 times
    assert m.max_per_node_load == 3
    assert m.max_load_node == "n01"

    # Tables & Plots
    rows = aggregate_by_condition([m])
    table = format_summary_table(rows)
    assert "| loss05 | relay |" in table

    plot_paths = generate_all_plots([m], tmp_path / "plots")
    assert len(plot_paths) == 6
    assert all(p.exists() and p.stat().st_size > 0 for p in plot_paths)


def test_wp10_zero_deliveries_no_crash(tmp_path: Path):
    run_dir = tmp_path / "empty_baseline_s1"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(
        json.dumps({"scenario": "empty", "variant": "baseline", "seed": 1}),
        encoding="utf-8",
    )
    _write_jsonl(
        run_dir / "n01.jsonl",
        [
            {"t": 1.0, "node": "n01", "event": "TEXT_SEND", "mid": "11" * 8, "recipient": "22" * 16, "size": 10},
            {"t": 1.0, "node": "n01", "event": "TX", "mid": "11" * 8, "type": "TEXT", "sender": "11" * 16, "ttl": 16, "size": 119},
        ],
    )

    m = compute_run_metrics(run_dir)
    assert m.text_delivery_ratio == 0.0
    assert m.latency_median_s is None
    assert m.overhead is None
    assert m.max_per_node_load == 1
    plots = generate_all_plots([m], tmp_path / "plots")
    assert len(plots) == 6
