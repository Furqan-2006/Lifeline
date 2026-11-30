"""Build a standalone HTML replay from a completed Lifeline emulation run."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from lifeline.__main__ import identity_for

CARRY_SECONDS = 5.0
MESSAGE_TYPES = {"TEXT", "SOS"}
MESSAGE_EVENTS = {"TEXT_SEND": "TEXT", "ACK_RX": "TEXT", "TEXT_END": "TEXT", "SOS_STATE": "SOS"}


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"{path}:{number}: {error.msg}") from error


def summarize_message(mid, kind, records, names_by_id, names_by_ip):
    message = {"mid": mid, "type": kind, "hops": [], "deliveries": [], "carries": []}
    origins = []
    arrivals = {}
    held = {}
    transmissions = {}
    lineage = []
    delivery_hops = []
    delivered_to = set()

    for t, node, event, fields in sorted(records, key=lambda row: (row[0], row[1])):
        sender_id = fields.get("sender", "").lower()
        origin = names_by_id.get(sender_id)
        if sender_id:
            message.setdefault("sender", origin or sender_id)
        if event == "TEXT_SEND":
            message.setdefault("sent", t)
            message.setdefault("sender", node)
            recipient = fields["recipient"].lower()
            message.setdefault("recipient", names_by_id.get(recipient, recipient))
        elif event == "SOS_STATE":
            origins.append((t, node))
            message.setdefault("status", fields["status"])
        elif event == "ACK_RX":
            message.setdefault("ack", t)
        elif event == "TEXT_END":
            message.setdefault("outcome", fields["outcome"])
        elif event == "BUF_PUT":
            held[node] = (t, arrivals.get(node))
        elif event == "BUF_EVICT":
            held.pop(node, None)
        elif event == "TX":
            if kind == "SOS" and (origin is None or node == origin):
                origins.append((t, origin or sender_id or node))
            if kind == "TEXT":
                put, previous_hop = held.get(node, (t, None))
                transmissions[node, fields.get("ttl")] = (previous_hop, put, t)
        elif event == "RX":
            tx = names_by_ip.get(fields["tx"], fields["tx"])
            arrivals[node] = len(message["hops"])
            message["hops"].append((t, tx, node))
            lineage.append(transmissions.get((tx, fields.get("ttl"))))
        elif event == "DELIVER" and node not in delivered_to:
            delivered_to.add(node)
            message["deliveries"].append((t, node))
            delivery_hops.append(arrivals.get(node))

    if origins:
        message["sent"], message["sender"] = min(origins)

    if kind == "TEXT":
        # Follow the RX that preceded delivery back through the buffered copies.
        # With no delivery, report waits that led to an observed reception.
        carries = set()
        visited = set()
        for hop in delivery_hops or range(len(lineage)):
            while hop is not None and hop not in visited and lineage[hop] is not None:
                visited.add(hop)
                previous_hop, put, tx_time = lineage[hop]
                if tx_time - put >= CARRY_SECONDS:
                    carries.add((put, tx_time, message["hops"][hop][1]))
                hop = previous_hop
        message["carries"] = sorted(carries)

    return message


def load_replay(run_dir: Path) -> dict:
    """Read C3 logs and retain only the data used by the replay views."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    plan_nodes = plan["nodes"]
    names = [node["name"] for node in plan_nodes]
    if not names or len(set(names)) != len(names):
        raise ValueError("plan.json must contain uniquely named nodes")

    seed = manifest["seed"]
    names_by_id = {identity_for(seed, name).node_id.hex(): name for name in names}
    names_by_ip = {f"10.0.0.{index}": name for index, name in enumerate(names, 1)}
    t0 = float(manifest["t0_monotonic"])
    duration = float(manifest["duration_s"])
    area = manifest.get("area_m", plan.get("area"))
    if not area or len(area) != 2 or not all(math.isfinite(x) and x > 0 for x in area):
        raise ValueError("run area must contain a positive width and height")

    positions = defaultdict(list)
    for row in read_rows(run_dir / "positions.jsonl"):
        positions[row["node"]].append((row["t"], row["x"], row["y"]))
    params = manifest.get("plan_params", {})
    nodes = []
    for node in plan_nodes:
        name = node["name"]
        role = None
        if name in params.get("droppers", []):
            role = "Dropper"
        if name == params.get("flooder"):
            role = "Flooder"
        nodes.append({
            "name": name,
            "node_class": node["node_class"],
            "role": role,
            "positions": sorted(positions[name] or node["waypoints"]),
        })

    start, end = 0.0, duration
    for node in nodes:
        if node["positions"]:
            start = min(start, node["positions"][0][0])
            end = max(end, node["positions"][-1][0])
    links = []
    drops = {}
    drop_counts = Counter()
    messages = defaultdict(list)
    for name in names:
        for row in read_rows(run_dir / f"{name}.jsonl"):
            event = row["event"]
            node = row["node"]
            kind = MESSAGE_EVENTS.get(event, row.get("type"))
            t = round(float(row["t"]) - t0, 6)
            if event in {"NEIGHBOR_UP", "NEIGHBOR_DOWN"}:
                peer = names_by_id.get(row["peer"].lower())
                if peer is None or peer == node:
                    continue
                links.append((t, node, peer, event == "NEIGHBOR_UP"))
            elif event == "DROP":
                reason = row["reason"]
                drop_counts[reason] += 1
                bucket = drops.setdefault((math.floor(t), node, reason), [t, 0])
                bucket[0] = min(bucket[0], t)
                bucket[1] += 1
            elif kind in MESSAGE_TYPES and event in {
                "TEXT_SEND", "ACK_RX", "TEXT_END", "SOS_STATE", "TX", "RX",
                "DELIVER", "BUF_PUT", "BUF_EVICT",
            }:
                if kind == "SOS" and event in {"BUF_PUT", "BUF_EVICT"}:
                    continue
                fields = {key: row[key] for key in ("sender", "recipient", "status", "ttl", "tx", "outcome")
                          if key in row}
                messages[kind, row["mid"]].append((t, node, event, fields))
            else:
                continue
            start, end = min(start, t), max(end, t)

    paths = [summarize_message(mid, kind, records, names_by_id, names_by_ip)
             for (kind, mid), records in messages.items()]
    paths.sort(key=lambda message: (message.get("sent", math.inf), message["mid"]))
    return {
        "scenario": manifest["scenario"], "variant": manifest["variant"], "seed": seed,
        "duration": duration, "start": start, "end": end, "area": area,
        "nodes": nodes, "links": sorted(links, key=lambda row: row[0]), "messages": paths,
        "drops": sorted((t, node, reason, count) for (_, node, reason), (t, count) in drops.items()),
        "drop_counts": dict(sorted(drop_counts.items())),
    }


def build(run_dir: Path, output: Path) -> None:
    data = json.dumps(load_replay(run_dir), separators=(",", ":"), allow_nan=False)
    assets = Path(__file__).resolve().parent
    html = (assets / "template.html").read_text(encoding="utf-8")
    html = html.replace("<!-- STYLES -->", (assets / "replay.css").read_text(encoding="utf-8"))
    html = html.replace("/* SCRIPT */", (assets / "replay.js").read_text(encoding="utf-8"))
    # Prevent input strings from closing the JSON script element.
    html = html.replace("<!-- RUN DATA -->", data.replace("<", "\\u003c"))
    output.write_text(html, encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        build(args.run_dir, args.output)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"dashboard: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
