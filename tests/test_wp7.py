"""WP7 checks with the same wiring the node process uses (build_services)."""

import asyncio
import json

from lifeline.__main__ import build_services, identity_for
from lifeline.protocol.codec import CODEC, build_envelope
from lifeline.protocol.envelope import Envelope, MsgType
from lifeline.runtime.clock import FakeClock
from lifeline.runtime.config import NodeConfig
from lifeline.runtime.eventlog import EventLogger, MemorySink
from lifeline.runtime.logschema import assert_valid_log
from lifeline.runtime.node import Node
from lifeline.runtime.rng import Rng
from lifeline.services.store import MessageStore
from lifeline.transport.memory import InMemoryNetwork

NAMES = ("n1", "n2", "n3", "n4")


class _Net:
    def __init__(self, names=NAMES, variant="relay"):
        self.clock = FakeClock()
        self.net = InMemoryNetwork(self.clock, Rng(1).child("net"))
        self.ids, self.sinks, self.nodes, self.svc, self.got = {}, {}, {}, {}, {}
        for name in names:
            self.ids[name] = identity_for(1, name)
            self.sinks[name] = MemorySink()
            self.nodes[name] = Node(
                name, NodeConfig(variant=variant), self.net.create_transport(name), self.clock,
                Rng(1).child(name), EventLogger(name, self.clock, sink=self.sinks[name]),
                CODEC, identity=self.ids[name])
            self.svc[name] = build_services(self.nodes[name])
            self.got[name] = []
            self.svc[name].text.on_text_received = lambda _s, body, n=name: self.got[n].append(body)

    async def start(self):
        for name, node in self.nodes.items():
            await node.start()
            self.svc[name].start(node)
        await self.clock.advance(0)

    async def run(self, seconds):
        for _ in range(int(seconds * 20)):
            await self.clock.advance(0.05)

    async def stop(self):
        for node in self.nodes.values():
            await node.stop()
        for sink in self.sinks.values():
            assert_valid_log(_lines(sink))

    def send(self, src, dst, body):
        return self.svc[src].text.send_text(self.ids[dst].public_key, body)

    def events(self, name, event):
        return [e for e in map(json.loads, _lines(self.sinks[name])) if e["event"] == event]


def _lines(sink):
    return [line for chunk in sink.lines for line in chunk.splitlines() if line]


def test_text_crosses_three_hops_is_acked_and_buffers_are_purged():
    async def scenario():
        h = _Net()
        for a, b in zip(NAMES, NAMES[1:]):
            h.net.set_link(a, b)
        await h.start()
        await h.run(3)
        mid = h.send("n1", "n4", "bridge down")
        await h.run(3)
        held = {n: h.svc[n].store.get_by_mid(mid) for n in NAMES}
        await h.stop()
        return h, mid, held

    h, mid, held = asyncio.run(scenario())
    assert h.got["n4"] == ["bridge down"]
    assert [e["mid"] for e in h.events("n1", "ACK_RX")] == [mid.hex()]
    assert held == dict.fromkeys(NAMES)  # the ACK purged every copy of the text


def test_a_carried_text_is_delivered_across_a_partition():
    async def scenario():
        h = _Net(("n1", "n2", "n3"))
        h.net.set_link("n1", "n2")
        await h.start()
        await h.run(3)
        h.send("n1", "n3", "carried")
        await h.run(3)
        before = list(h.got["n3"])
        h.net.set_link("n1", "n2", up=False)  # n2 walks away with the text
        await h.run(10)
        h.net.set_link("n2", "n3")
        await h.run(8)
        after = list(h.got["n3"])
        h.net.set_link("n2", "n3", up=False)  # and walks back with the ACK
        await h.run(10)
        h.net.set_link("n1", "n2")
        await h.run(8)
        await h.stop()
        return h, before, after

    h, before, after = asyncio.run(scenario())
    assert before == [] and after == ["carried"]
    assert len(h.events("n1", "ACK_RX")) == 1
    assert any(e["trigger"] == "encounter" for e in h.events("n2", "REOFFER"))


def test_an_ack_from_anyone_but_the_recipient_changes_nothing():
    async def scenario():
        h = _Net(("n1", "n2", "n3"))
        h.net.set_link("n1", "n2")  # n3 is unreachable, so the text stays buffered
        await h.start()
        await h.run(3)
        mid = h.send("n1", "n3", "hello")
        forged = build_envelope(h.ids["n2"], 5000, MsgType.ACK, mid, ttl=16,
                                recipient=h.ids["n1"].node_id)
        h.svc["n2"].flood.submit(forged)
        await h.run(1)
        held = h.svc["n1"].store.get_by_mid(mid), h.svc["n2"].store.get_by_mid(mid)
        retained = mid in h.svc["n1"].text.retained
        await h.stop()
        return held, retained

    held, retained = asyncio.run(scenario())
    assert all(held) and retained


def test_store_eviction_with_and_without_priorities():
    def env(seq, priority):
        return Envelope(version=1, msg_type=MsgType.TEXT, priority=priority, ttl=16,
                        msg_id=seq.to_bytes(8, "big"), seq_num=seq, sender_pubkey=b"k" * 32,
                        recipient_node_id=bytes(16), payload_len=0)

    relay = MessageStore(capacity=2, use_priorities=True)
    relay.put(env(1, 2), 1.0)
    relay.put(env(2, 0), 2.0)
    assert relay.put(env(3, 0), 3.0) == [(b"k" * 32, 1)]
    assert relay.put(env(4, 3), 4.0) == []  # worse than everything held

    baseline = MessageStore(capacity=2, use_priorities=False)
    baseline.put(env(1, 0), 1.0)
    baseline.put(env(2, 2), 2.0)
    assert baseline.put(env(3, 2), 3.0) == [(b"k" * 32, 1)]


def test_only_the_latest_sos_of_a_sender_is_buffered():
    def sos(seq):
        return build_envelope(identity_for(1, "n1"), seq, MsgType.SOS, bytes(9), ttl=16)

    store = MessageStore()
    store.put(sos(1), 1.0)
    store.put(sos(2), 2.0)
    store.put(sos(1), 3.0)  # arrives late: ignored
    assert [seq for _, seq in store.messages] == [2]


def test_an_ack_stops_being_reoffered():
    async def scenario():
        h = _Net(("n1", "n2"))
        h.net.set_link("n1", "n2")
        await h.start()
        await h.run(3)
        h.send("n1", "n2", "hi")
        await h.run(60)
        offers = [e for e in h.events("n2", "REOFFER")]
        await h.stop()
        return offers

    assert len(asyncio.run(scenario())) <= 2
