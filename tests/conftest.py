import hashlib
import json
from contextlib import asynccontextmanager

import pytest

from lifeline.protocol.codec import CODEC
from lifeline.protocol.crypto import identity_from_seed
from lifeline.runtime.clock import FakeClock
from lifeline.runtime.config import NodeConfig
from lifeline.runtime.eventlog import EventLogger, MemorySink
from lifeline.runtime.logschema import assert_valid_log
from lifeline.runtime.node import Node
from lifeline.runtime.rng import Rng
from lifeline.services.flood import FloodEngine
from lifeline.services.neighbors import NeighborManager
from lifeline.transport.memory import InMemoryNetwork


class Network:
    def __init__(self, count, ttl):
        self.clock = FakeClock()
        self.net = InMemoryNetwork(self.clock, Rng(42))
        self.nodes, self.neighbors, self.floods, self.sinks = [], [], [], []
        for number in range(count):
            name = f"n{number}"
            identity = identity_from_seed(hashlib.sha256(name.encode()).digest())
            sink = MemorySink()
            node = Node(
                name, NodeConfig(default_ttl=ttl), self.net.create_transport(name),
                self.clock, Rng(number), EventLogger(name, self.clock, sink=sink),
                CODEC, identity=identity,
            )
            neighbors = NeighborManager(node)
            self.nodes.append(node)
            self.neighbors.append(neighbors)
            self.floods.append(FloodEngine(node, neighbors))
            self.sinks.append(sink)

    def line(self):
        for left, right in zip(self.nodes, self.nodes[1:]):
            self.net.set_link(left.ctx.name, right.ctx.name)

    @asynccontextmanager
    async def running(self):
        try:
            for node in self.nodes:
                await node.start()
            for manager in self.neighbors:
                manager.start()
            await self.clock.advance(0)
            yield
        finally:
            for node in self.nodes:
                await node.stop()
            for sink in self.sinks:
                assert_valid_log(line for chunk in sink.lines for line in chunk.splitlines())

    async def advance(self, seconds):
        deadline = self.clock.now() + seconds
        while self.clock.now() < deadline:
            await self.clock.advance(min(0.05, deadline - self.clock.now()))

    def events(self, node, event):
        return [
            record for chunk in self.sinks[node].lines for line in chunk.splitlines()
            if (record := json.loads(line))["event"] == event
        ]


@pytest.fixture
def wp8_network():
    return Network
