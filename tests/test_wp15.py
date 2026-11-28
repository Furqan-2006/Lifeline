"""WP15 attackers on the in-memory network, and the attack plans."""

import asyncio

import pytest

from emulation.attacks import start_sos_flood
from emulation.planner import build_plan
from emulation.security_runs import DEFAULT_SCENARIO, attack_plan
from lifeline.protocol.codec import build_envelope
from lifeline.protocol.envelope import MsgType
from lifeline.runtime.config import NodeConfig, load_scenario


def test_a_dropping_relay_delivers_but_does_not_forward(wp8_network):
    async def scenario():
        h = wp8_network(3, 16)
        h.line()
        got = {1: [], 2: []}
        for i in got:
            h.floods[i].on_deliver(got[i].append)
        h.floods[1].forwarding = False
        async with h.running():
            await h.advance(3)
            h.floods[0].submit(build_envelope(h.nodes[0].ctx.identity, h.nodes[0].next_sequence(),
                                              MsgType.SOS, bytes(9), ttl=16))
            await h.advance(2)
        return len(got[1]), len(got[2])

    assert asyncio.run(scenario()) == (1, 0)


@pytest.mark.parametrize("limits, expected", [(True, 1), (False, 50)])
def test_rate_limits_stop_an_sos_flood_at_the_first_hop(wp8_network, limits, expected):
    async def scenario():
        h = wp8_network(3, 16)
        for node in h.nodes:
            node.config = node.config.replace(rate_limits=limits)
        for flood in h.floods:
            flood._cfg = flood._cfg.replace(rate_limits=limits)
        h.line()
        got = []
        h.floods[2].on_deliver(got.append)
        async with h.running():
            await h.advance(3)
            start_sos_flood(h.nodes[0], h.floods[0], rate=10.0, duration_s=5.0)
            await h.advance(7)
        return len(got)

    assert asyncio.run(scenario()) == expected


def test_rate_limits_flag_only_matters_for_relay():
    assert NodeConfig().use_rate_limits
    assert not NodeConfig(rate_limits=False).use_rate_limits
    assert NodeConfig(rate_limits=False).use_jitter  # everything else stays Relay
    assert not NodeConfig(variant="baseline").use_rate_limits


def test_attack_plans_keep_the_evaluation_workload():
    plan = build_plan(load_scenario(DEFAULT_SCENARIO))
    dropped, jobs = attack_plan(plan, "drop")
    assert len(dropped.params["droppers"]) == 3
    assert (dropped.nodes, dropped.texts, dropped.sos) == (plan.nodes, plan.texts, plan.sos)
    assert sum(j["kind"] == "drop" for items in jobs.values() for j in items) == 3

    flooded, jobs = attack_plan(plan, "flood")
    flooder = flooded.params["flooder"]
    assert flooder not in {j.node for j in plan.sos}
    assert [j["kind"] for j in jobs[flooder]].count("sos_flood") == 1
    assert attack_plan(plan, "flood-nolimit")[0].params["flooder"] == flooder
    assert len({attack_plan(plan, a)[0].name for a in ("drop", "flood", "flood-nolimit")}) == 3
