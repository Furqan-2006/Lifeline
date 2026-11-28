"""WP15 security experiments: the evaluation scenario with attackers added.

    sudo python3 -m emulation.security_runs drop          --seed 1
    sudo python3 -m emulation.security_runs flood         --seed 1
    sudo python3 -m emulation.security_runs flood-nolimit --seed 1

All three use the Relay variant. Nodes, movement, texts and SOS are the same as
in the evaluation run of the same scenario and seed, which is the control.

  drop           10% of the nodes accept messages but never forward them
  flood          one handheld sends 10 validly signed SOS per second
  flood-nolimit  the same flood with every rate limit switched off
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from emulation.planner import NODE_CLASS_HANDHELD, Plan, build_plan, with_seed
from emulation.scenario_runner import RunOptions, run_dir_of, run_plan, workload_files
from lifeline.runtime.config import load_scenario
from lifeline.runtime.rng import Rng

ATTACKS = ("drop", "flood", "flood-nolimit")
DROP_FRACTION = 0.10
FLOOD_RATE = 10.0     # beacons per second
FLOOD_START_S = 60.0  # after the warm-up
FLOOD_TAIL_S = 60.0   # stops this long before the end
DEFAULT_SCENARIO = Path(__file__).parent / "scenarios" / "loss10.toml"


def attack_plan(plan: Plan, attack: str) -> tuple[Plan, dict[str, list[dict]]]:
    """The plan renamed for the attack, and the workload including the attackers' jobs."""
    if attack not in ATTACKS:
        raise ValueError(f"attack must be one of {ATTACKS}")
    rng = Rng(plan.seed).child("attack")
    names = [n.name for n in plan.nodes]
    jobs = workload_files(plan)
    params = dict(plan.params, attack=attack)
    if attack == "drop":
        rng.shuffle(names)
        droppers = sorted(names[:max(1, round(DROP_FRACTION * len(names)))])
        for name in droppers:
            jobs[name].insert(0, {"t": 0.0, "kind": "drop"})
        params["droppers"] = droppers
    else:
        origins = {job.node for job in plan.sos}  # genuine SOS senders cannot be the flooder
        flooder = rng.choice([n.name for n in plan.nodes
                              if n.node_class == NODE_CLASS_HANDHELD and n.name not in origins])
        jobs[flooder].append({"t": FLOOD_START_S, "kind": "sos_flood", "rate": FLOOD_RATE,
                              "duration": plan.duration_s - FLOOD_START_S - FLOOD_TAIL_S})
        params.update(flooder=flooder, flood_rate=FLOOD_RATE)
    return replace(plan, name=f"{plan.name}_{attack}", params=params), jobs


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m emulation.security_runs")
    p.add_argument("attack", choices=ATTACKS)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--scenario", type=Path, default=DEFAULT_SCENARIO)
    p.add_argument("--out", type=Path, default=Path("runs"))
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    ns = p.parse_args(argv)
    try:
        plan = build_plan(with_seed(load_scenario(ns.scenario), ns.seed))
        plan, jobs = attack_plan(plan, ns.attack)
        options = RunOptions(variant="relay", out_root=ns.out, force=ns.force, dry_run=ns.dry_run,
                             rate_limits=ns.attack != "flood-nolimit")
        run_plan(plan, options, workload=jobs)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"security: {exc}", file=sys.stderr)
        return 2
    print(f"run directory: {run_dir_of(plan, 'relay', ns.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
