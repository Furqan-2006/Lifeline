"""Integration demo (WP11): one scripted 12-node run covering checkpoints I1 to I3.

    sudo python3 -m emulation.demo run      # Mininet-WiFi, about 5 minutes
    python3 -m emulation.demo check         # PASS or FAIL per demo, from the logs

Layout (handhelds only, 100 m range):

    . n08 . . n09 . . n10 n12 -- mule -->
    n01 n02 n03 n04 n05 n06 n07                     n11 (cut off)

n01..n07 are 80 m apart. n11 is out of everyone's reach; n12 walks from n07 to
n11 and back, carrying the text there and the ACK home.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from emulation.planner import NodePlan, Plan
from emulation.scenario_runner import RunOptions, run_dir_of, run_plan
from lifeline.__main__ import identity_for

SEED = 1
RUN_NAME = "demo"
DURATION_S = 190.0
MULE_LEAVES_S = 60.0
DEFAULT_TTL = 16
CLUSTER = [f"n{i:02d}" for i in range(1, 11)] + ["n12"]

WORKLOAD = {
    # node: jobs, times in seconds after run start
    "n01": [{"t": 5.0, "kind": "text_discover", "to": "n07"},   # I2: key discovery, 6 hops
            {"t": 20.0, "kind": "text", "to": "n11"}],          # I3: across a partition
    "n02": [{"t": 15.0, "kind": "sos"},                         # I3: repeats ...
            {"t": 50.0, "kind": "sos_cancel"}],                 # ... until cancelled
    "n10": [{"t": 40.0, "kind": "forge", "victim": "n02"},      # I3: forged
            {"t": 45.0, "kind": "replay"}],                     # I3: replayed
}


def demo_plan() -> Plan:
    positions = {f"n{i:02d}": (80.0 * (i - 1), 50.0) for i in range(1, 8)}
    positions.update(n08=(80.0, 100.0), n09=(240.0, 100.0), n10=(400.0, 100.0), n11=(900.0, 50.0))
    nodes = [NodePlan(name, 0, 100.0, ((0.0, x, y),)) for name, (x, y) in sorted(positions.items())]
    mule = ((0.0, 480.0, 100.0), (MULE_LEAVES_S, 480.0, 100.0), (90.0, 900.0, 100.0),
            (120.0, 900.0, 100.0), (150.0, 480.0, 100.0))
    nodes.append(NodePlan("n12", 0, 100.0, mule))
    return Plan(name=RUN_NAME, seed=SEED, duration_s=DURATION_S, width_m=1000.0, height_m=200.0,
                params={"receiver_loss_probability": 0.05, "per_hop_delay_ms": 20.0},
                nodes=tuple(nodes), texts=(), sos=(), verified_pairs=())


def check(rundir: Path) -> list[tuple[str, bool, str]]:
    """(demo, passed, evidence) rows, from the run's logs and the attackers' output."""
    events = sorted((json.loads(line) for path in rundir.glob("n*.jsonl")
                     for line in path.read_text(encoding="utf-8").splitlines()),
                    key=lambda e: e["t"])
    ids = {name.name: identity_for(SEED, name.name).node_id.hex() for name in demo_plan().nodes}
    t0 = json.loads((rundir / "manifest.json").read_text(encoding="utf-8")).get("t0_monotonic", 0.0)

    def find(event, node=None, **fields):
        return [e for e in events if e["event"] == event and (node is None or e["node"] == node)
                and all(e.get(k) == v for k, v in fields.items())]

    def hops(mid, node):
        rx = find("RX", node, mid=mid)
        return DEFAULT_TTL - rx[0]["ttl"] + 1 if rx else 0

    def text_to(name):
        sent = find("TEXT_SEND", "n01", recipient=ids[name])
        if not sent:
            return None, [], False
        mid = sent[0]["mid"]
        return mid, find("DELIVER", name, mid=mid), bool(find("ACK_RX", "n01", mid=mid))

    rows = []
    sos = find("SOS_STATE", "n02")
    active = [e for e in sos if e["status"] == "active"]
    cancel = [e for e in sos if e["status"] == "cancel"]

    far = max((hops(active[0]["mid"], n) for n in CLUSTER if n != "n02"), default=0) if active else 0
    up = {e["node"] for e in find("NEIGHBOR_UP")}
    rows.append(("I1 signed HELLO and SOS over 2+ hops", len(up) == 12 and far >= 2,
                 f"{len(up)}/12 nodes found neighbors, SOS reached {far} hops"))

    mid, delivered, acked = text_to("n07")
    asked = bool(find("TX", "n01", type="KEY_REQUEST"))
    learned = bool(find("KEY_LEARNED", "n01", peer=ids["n07"], via="reply"))
    n_hops = hops(mid, "n07") if mid else 0
    rows.append(("I2 key discovery, encrypted text over 3+ hops, ACK",
                 asked and learned and bool(delivered) and acked and n_hops >= 3,
                 f"KEY_REQUEST {asked}, key from reply {learned}, {n_hops} hops, ACK {acked}"))

    others = [n for n in CLUSTER if n != "n02"]
    got_active = [n for n in others if any(find("DELIVER", n, mid=e["mid"]) for e in active)]
    got_cancel = [n for n in others if cancel and find("DELIVER", n, mid=cancel[0]["mid"])]
    after = [e for e in active if cancel and e["t"] > cancel[0]["t"]]
    rows.append(("I3 SOS spreads, repeats, stops when cancelled",
                 len(active) >= 2 and len(cancel) == 1 and not after
                 and len(got_active) == len(others) == len(got_cancel),
                 f"{len(active)} beacons, {len(got_active)}/{len(others)} got SOS, "
                 f"{len(got_cancel)}/{len(others)} got cancel, {len(after)} after cancel"))

    mid, delivered, acked = text_to("n11")
    when = delivered[0]["t"] - t0 if delivered else None
    rows.append(("I3 text carried across a partition",
                 bool(delivered) and when > MULE_LEAVES_S and acked,
                 f"delivered at t={when:.0f}s (mule left at {MULE_LEAVES_S:.0f}s), ACK {acked}"
                 if delivered else "not delivered"))

    out = (rundir / "n10.out").read_text(encoding="utf-8") if (rundir / "n10.out").is_file() else ""
    mids = dict(re.findall(r"ATTACK (forge|replay) mid=([0-9a-f]+)", out))
    bad = find("DROP", mid=mids.get("forge"), reason="BAD_SIG") if "forge" in mids else []
    accepted = find("DELIVER", mid=mids.get("forge")) if "forge" in mids else []
    rows.append(("I3 forged message rejected", bool(bad) and not accepted,
                 f"{len(bad)} BAD_SIG drops, {len(accepted)} deliveries"))

    sent = find("TX", "n10", mid=mids.get("replay")) if "replay" in mids else []
    dropped = [e for e in find("DROP", mid=mids.get("replay"))
               if e["reason"] in ("DUPLICATE", "REPLAY") and sent and e["t"] >= sent[-1]["t"]]
    seen = [(e["node"], e["mid"]) for e in find("DELIVER")]
    rows.append(("I3 replayed message rejected", bool(dropped) and len(seen) == len(set(seen)),
                 f"{len(dropped)} drops after the replay, {len(seen) - len(set(seen))} double deliveries"))
    return rows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m emulation.demo")
    p.add_argument("action", choices=("run", "check"))
    p.add_argument("--out", type=Path, default=Path("runs"))
    ns = p.parse_args(argv)
    options = RunOptions(out_root=ns.out, force=True)
    rundir = run_dir_of(demo_plan(), options.variant, ns.out)
    if ns.action == "run":
        try:
            run_plan(demo_plan(), options, workload=WORKLOAD)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"demo: {exc}", file=sys.stderr)
            return 2
        print(f"run directory: {rundir}")
        return 0
    rows = check(rundir)
    for name, passed, evidence in rows:
        print(f"{'PASS' if passed else 'FAIL'}  {name}\n      {evidence}")
    return 0 if all(passed for _, passed, _ in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
