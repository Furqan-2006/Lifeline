"""Node entrypoint: one Lifeline process per station.

    python3 -m lifeline --name n01 --log-dir runs/x --broadcast 10.255.255.255 ...

Wires the runtime, UDP transport, neighbor manager and flood engine, then runs
the node's workload until SIGTERM or SIGINT. The flags are the ones
``emulation/scenario_runner.py`` emits.

Not wired yet: TEXT jobs (waiting for WP7) are skipped with a warning, and an
SOS job sends a single beacon at position (0, 0); repeat, cancel and real
positions belong to WP8.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import signal
import struct
import sys
from pathlib import Path

from lifeline.protocol.codec import CODEC, build_envelope
from lifeline.protocol.crypto import Identity, identity_from_seed
from lifeline.protocol.envelope import MsgType
from lifeline.runtime.clock import SystemClock
from lifeline.runtime.config import NodeConfig, load_node_config
from lifeline.runtime.eventlog import EventLogger
from lifeline.runtime.node import Node
from lifeline.runtime.rng import Rng
from lifeline.services.flood import FloodEngine
from lifeline.services.neighbors import NeighborManager
from lifeline.transport.udp import TransportBindError, UdpTransport

_log = logging.getLogger("lifeline.main")


def identity_for(seed: int, name: str) -> Identity:
    """Emulation only: every node can derive every other node's public key."""
    return identity_from_seed(hashlib.sha256(f"{seed}:{name}".encode()).digest())


def send_sos(node: Node, flood: FloodEngine) -> None:
    payload = struct.pack(">iiB", 0, 0, 0)  # latitude, longitude, status active (C1.4)
    envelope = build_envelope(node.ctx.identity, node.next_sequence(), MsgType.SOS, payload,
                              ttl=node.config.default_ttl)
    node.ctx.log.log("SOS_STATE", mid=envelope.msg_id, status="active")
    flood.submit(envelope)


def schedule_workload(node: Node, flood: FloodEngine, jobs: list[dict], start_at: float) -> None:
    """``t`` in each job is seconds after ``start_at`` (monotonic clock)."""
    for job in jobs:
        delay = max(0.0, start_at + job["t"] - node.ctx.clock.now())
        if job["kind"] == "sos":
            node.call_later(delay, lambda: send_sos(node, flood))
        else:
            _log.warning("%s: %s job at t=%.1f skipped, not implemented yet",
                         node.name, job["kind"], job["t"])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python3 -m lifeline", description="Run one Lifeline node.")
    p.add_argument("--name", required=True)
    p.add_argument("--config", type=Path, help="node TOML (default: C4 defaults)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--log-dir", type=Path, required=True)
    p.add_argument("--state-dir", type=Path)
    p.add_argument("--port", type=int, default=5005)
    p.add_argument("--broadcast", required=True)
    p.add_argument("--own-addr", required=True)
    p.add_argument("--receiver-loss", type=float, default=0.0)
    p.add_argument("--receiver-delay-ms", type=float, default=0.0)
    p.add_argument("--node-class", type=int, choices=(0, 1), default=0)
    p.add_argument("--workload", type=Path)
    p.add_argument("--start-at", type=float, help="monotonic time of run start (default: now)")
    return p.parse_args(argv)


async def run(ns: argparse.Namespace) -> None:
    config = load_node_config(ns.config) if ns.config else NodeConfig()
    jobs = json.loads(ns.workload.read_text(encoding="utf-8")) if ns.workload else []
    clock = SystemClock()
    rng = Rng(ns.seed).child(ns.name)
    transport = UdpTransport("0.0.0.0", ns.port, clock, rng, broadcast_addr=ns.broadcast,
                             own_addrs=(ns.own_addr,), receiver_loss=ns.receiver_loss,
                             receiver_delay_ms=ns.receiver_delay_ms)
    await transport.start()  # before the log is opened for events: a bind error leaves it empty
    logger = EventLogger(ns.name, clock, path=ns.log_dir / f"{ns.name}.jsonl")
    node = Node(ns.name, config, transport, clock, rng, logger, CODEC,
                identity=identity_for(ns.seed, ns.name), state_dir=ns.state_dir)
    neighbors = NeighborManager(node, node_class=ns.node_class)
    flood = FloodEngine(node, neighbors)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    await node.start()
    neighbors.start()
    schedule_workload(node, flood, jobs, clock.now() if ns.start_at is None else ns.start_at)
    try:
        await stop.wait()
    finally:
        await node.stop()  # flushes and closes the log


def main(argv: list[str] | None = None) -> int:
    ns = parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(run(ns))
    except (TransportBindError, OSError, ValueError) as exc:
        print(f"lifeline: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
