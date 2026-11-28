"""WP9 checks that need no Mininet: receiver delay, node workload, runner file handling."""

import asyncio
from pathlib import Path

from emulation.planner import build_plan
from emulation.scenario_runner import RunOptions, node_command, node_errors, write_run_files
from lifeline.__main__ import parse_args
from lifeline.runtime.clock import FakeClock
from lifeline.runtime.config import load_scenario
from lifeline.runtime.eventlog import FileSink
from lifeline.runtime.rng import Rng
from lifeline.transport.udp import UdpTransport

SCENARIOS = Path(__file__).resolve().parent.parent / "emulation" / "scenarios"


def test_receiver_delay_holds_a_frame_for_the_configured_time():
    async def scenario():
        clock = FakeClock()
        udp = UdpTransport("0.0.0.0", 0, clock, Rng(1), broadcast_addr="127.255.255.255",
                           receiver_delay_ms=20.0)
        udp._on_datagram(b"x", "10.0.0.2")
        await clock.advance(0.0)  # let the delivery task register its sleep
        await clock.advance(0.019)
        early = udp.counters["delivered"]
        await clock.advance(0.002)
        late = udp.counters["delivered"]
        udp.close()
        return early, late

    assert asyncio.run(scenario()) == (0, 1)


def test_every_scenario_builds_with_a_unique_name():
    plans = {p.name: build_plan(load_scenario(p)) for p in SCENARIOS.glob("*.toml")}
    assert len({plan.name for plan in plans.values()}) == len(plans)
    losses = {plans[f"loss{n}.toml"].params["receiver_loss_probability"] for n in (5, 10, 15)}
    assert losses == {0.05, 0.10, 0.15}


def test_the_node_accepts_the_command_the_runner_emits(tmp_path):
    plan = build_plan(load_scenario(SCENARIOS / "smoke5.toml"))
    command = node_command(plan, plan.nodes[0], 1, tmp_path, 100.0, RunOptions())
    ns = parse_args(command.split()[3:])  # drop "python -m lifeline"
    assert ns.name == "n01" and ns.own_addr == "10.0.0.1" and ns.start_at == 100.0


def test_rerun_removes_old_logs_and_silent_nodes_are_reported(tmp_path):
    plan = build_plan(load_scenario(SCENARIOS / "smoke5.toml"))
    (tmp_path / "n01.jsonl").write_text("old\n")
    write_run_files(plan, RunOptions(), tmp_path, 0.0)
    assert not (tmp_path / "n01.jsonl").exists()
    for node in plan.nodes:
        (tmp_path / f"{node.name}.out").write_text("")
        (tmp_path / f"{node.name}.jsonl").write_text("{}\n" if node.name != "n03" else "")
    assert node_errors(plan, tmp_path) == ["n03"]


def test_a_log_write_is_on_disk_before_the_node_stops(tmp_path):
    sink = FileSink(tmp_path / "n01.jsonl")
    sink.write("{}\n")
    assert (tmp_path / "n01.jsonl").stat().st_size > 0  # the runner waits for this
    sink.close()
