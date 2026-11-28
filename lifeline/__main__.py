"""Node entrypoint: one Lifeline process per station.

    python3 -m lifeline --name n01 --log-dir runs/x --broadcast 10.255.255.255 ...

Wires the runtime, UDP transport, neighbor manager, flood engine and services,
then runs the node's workload until SIGTERM or SIGINT. The flags are the ones
``emulation/scenario_runner.py`` emits.

Emulation shortcut: a node derives a text recipient's public key from the seed
and the node name (a seeded contact list), so runs send no KEY_REQUEST.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from emulation.attacks import Replayer, forge, start_sos_flood
from emulation.planner import position_at
from lifeline.protocol.codec import CODEC
from lifeline.protocol.crypto import Identity, identity_from_seed, node_id_of
from lifeline.runtime.clock import SystemClock
from lifeline.runtime.config import NodeConfig, load_node_config
from lifeline.runtime.eventlog import EventLogger
from lifeline.runtime.node import Node
from lifeline.runtime.rng import Rng
from lifeline.services.flood import FloodEngine
from lifeline.services.keys import KeyService
from lifeline.services.neighbors import NeighborManager
from lifeline.services.reoffer import ReofferScheduler
from lifeline.services.sos import SosService
from lifeline.services.store import MessageStore
from lifeline.services.text import TextService
from lifeline.services.trust import TrustStore
from lifeline.transport.udp import TransportBindError, UdpTransport

_log = logging.getLogger("lifeline.main")
_METRES_PER_DEGREE = 111_320.0


def identity_for(seed: int, name: str) -> Identity:
    """Emulation only: every node can derive every other node's public key."""
    return identity_from_seed(hashlib.sha256(f"{seed}:{name}".encode()).digest())


@dataclass
class Services:
    neighbors: NeighborManager
    flood: FloodEngine
    store: MessageStore
    keys: KeyService
    sos: SosService
    text: TextService
    reoffer: ReofferScheduler

    def start(self, node: Node) -> None:
        """Call after ``node.start()``."""
        self.neighbors.start()
        node.spawn(self.reoffer.run(), "reoffer")


def build_services(node: Node, node_class: int = 0,
                   position: Callable[[], tuple[float, float]] = lambda: (0.0, 0.0)) -> Services:
    cfg, ctx = node.config, node.ctx
    neighbors = NeighborManager(node, node_class=node_class)
    store = MessageStore(cfg.buffer_capacity, cfg.retention_s, cfg.use_priorities,
                         cfg.reoffer_initial_s, logger=ctx.log)
    flood = FloodEngine(node, neighbors, store)
    keys = KeyService(node, flood, neighbors, TrustStore())
    sos = SosService(node, flood, position)
    text = TextService(ctx.identity, cfg, ctx.clock, store, ctx.log, node.next_sequence, flood.submit)
    reoffer = ReofferScheduler(cfg, ctx.clock, store, ctx.log, flood.submit,
                               on_expire_check=text.expire_retained)
    flood.on_deliver(text.on_deliver)
    flood.on_accept(reoffer.on_ack_overheard)
    flood.on_duplicate(reoffer.on_neighbor_rebroadcast)
    neighbors.on_new_neighbor(reoffer.on_new_neighbor)
    return Services(neighbors, flood, store, keys, sos, text, reoffer)


def schedule_workload(node: Node, services: Services, jobs: list[dict], start_at: float,
                      seed: int) -> None:
    """``t`` in each job is seconds after ``start_at`` (monotonic clock)."""
    replayer = (Replayer(node, services.flood)
                if any(job["kind"] == "replay" for job in jobs) else None)
    for job in jobs:
        delay = max(0.0, start_at + job["t"] - node.ctx.clock.now())
        if job["kind"] == "sos":
            node.call_later(delay, services.sos.start)  # repeats until the node stops
        elif job["kind"] == "text":
            def send(to: str = job["to"]) -> None:
                services.text.send_text(identity_for(seed, to).public_key,
                                        f"text from {node.name} to {to}")
            node.call_later(delay, send)
        elif job["kind"] == "sos_cancel":
            node.call_later(delay, services.sos.cancel)
        elif job["kind"] == "text_discover":
            # The contact list holds only the NodeID; the key is fetched with KEY_REQUEST.
            async def discover_and_send(wait: float = delay, to: str = job["to"]) -> None:
                await node.ctx.clock.sleep(wait)
                key = await services.keys.resolve(node_id_of(identity_for(seed, to).public_key),
                                                  timeout_s=30.0)
                services.text.send_text(key, f"text from {node.name} to {to}")
            node.spawn(discover_and_send(), "text-discover")
        elif job["kind"] == "forge":
            def attack(victim: str = job["victim"]) -> None:
                forge(node, identity_for(seed, victim).public_key)
            node.call_later(delay, attack)
        elif job["kind"] == "replay":
            node.call_later(delay, replayer.replay)
        elif job["kind"] == "drop":
            services.flood.forwarding = False  # accepts and delivers, never forwards
        elif job["kind"] == "sos_flood":
            def flood_now(rate: float = job["rate"], duration: float = job["duration"]) -> None:
                start_sos_flood(node, services.flood, rate, duration)
            node.call_later(delay, flood_now)
        else:
            _log.warning("%s: unknown workload kind %r", node.name, job["kind"])


def position_source(plan_path: Path, name: str, clock, start_at: float) -> Callable[[], tuple[float, float]]:
    """(latitude, longitude) following the planned path, with the area's corner at (0, 0)."""
    if not plan_path.is_file():
        return lambda: (0.0, 0.0)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    waypoints = next(tuple(map(tuple, n["waypoints"])) for n in plan["nodes"] if n["name"] == name)

    def position() -> tuple[float, float]:
        x, y = position_at(waypoints, clock.now() - start_at)
        return y / _METRES_PER_DEGREE, x / _METRES_PER_DEGREE

    return position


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
    start_at = clock.now() if ns.start_at is None else ns.start_at
    services = build_services(node, ns.node_class,
                              position_source(ns.log_dir / "plan.json", ns.name, clock, start_at))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    await node.start()
    services.start(node)
    schedule_workload(node, services, jobs, start_at, ns.seed)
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
