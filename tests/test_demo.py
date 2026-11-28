"""The WP11 demo script, run on the in-memory network with the demo's layout and movement."""

import asyncio
import json
import logging
import math

from emulation.demo import DURATION_S, SEED, WORKLOAD, check, demo_plan
from emulation.planner import position_at
from lifeline.__main__ import build_services, identity_for, schedule_workload
from lifeline.protocol.codec import CODEC, build_envelope
from lifeline.protocol.envelope import MsgType
from lifeline.runtime.clock import FakeClock
from lifeline.runtime.config import NodeConfig
from lifeline.runtime.eventlog import EventLogger, MemorySink
from lifeline.runtime.node import Node
from lifeline.runtime.rng import Rng
from lifeline.transport.memory import InMemoryNetwork


def test_every_demo_passes_in_memory(tmp_path):
    plan = demo_plan()
    sinks = {}

    async def scenario():
        clock = FakeClock()
        net = InMemoryNetwork(clock, Rng(1).child("net"), default_loss=0.05, default_delay_ms=20)
        nodes, services = {}, {}
        for p in plan.nodes:
            sinks[p.name] = MemorySink()
            nodes[p.name] = Node(p.name, NodeConfig(), net.create_transport(p.name), clock,
                                 Rng(1).child(p.name),
                                 EventLogger(p.name, clock, sink=sinks[p.name]), CODEC,
                                 identity=identity_for(SEED, p.name))
            services[p.name] = build_services(nodes[p.name])

        def move(t):
            where = {n.name: position_at(n.waypoints, t) for n in plan.nodes}
            net.set_adjacency({a: {b for b in where if b != a and math.dist(where[a], where[b]) <= 100}
                               for a in where})

        move(0.0)
        for name, node in nodes.items():
            await node.start()
            services[name].start(node)
            schedule_workload(node, services[name], WORKLOAD.get(name, []), 0.0, SEED)
        await clock.advance(0)
        for step in range(int(DURATION_S * 20)):
            if step % 10 == 0:
                move(step / 20)
            await clock.advance(0.05)
        for node in nodes.values():
            await node.stop()

    # The attackers report their message IDs through logging; the runner captures that in n10.out.
    handler = logging.FileHandler(tmp_path / "n10.out")
    logging.getLogger("lifeline.attack").addHandler(handler)
    try:
        asyncio.run(scenario())
    finally:
        logging.getLogger("lifeline.attack").removeHandler(handler)
        handler.close()
    for name, sink in sinks.items():
        (tmp_path / f"{name}.jsonl").write_text("".join(sink.lines))
    (tmp_path / "manifest.json").write_text(json.dumps({"t0_monotonic": 0.0}))

    failed = [(name, evidence) for name, passed, evidence in check(tmp_path) if not passed]
    assert failed == []


def test_a_cancel_right_after_a_beacon_is_not_rate_limited(wp8_network):
    async def scenario():
        h = wp8_network(2, 16)
        h.line()
        got = []
        h.floods[1].on_deliver(lambda env: got.append(env.payload[8]))
        async with h.running():
            await h.advance(3)
            for status in (0, 0, 1, 1):  # second beacon and second cancel are within 10 s
                h.floods[0].submit(build_envelope(
                    h.nodes[0].ctx.identity, h.nodes[0].next_sequence(), MsgType.SOS,
                    bytes(8) + bytes([status]), ttl=16))
                await h.advance(1)
        return got

    assert asyncio.run(scenario()) == [0, 1]
