import asyncio
import json

import pytest

from lifeline.protocol.codec import build_envelope
from lifeline.protocol.envelope import MsgType
from lifeline.services.keys import KeyService
from lifeline.services.trust import TrustStore


def test_nonadjacent_discovery_coalesces_requests(wp8_network):
    async def scenario():
        h = wp8_network(3, 4)
        h.line()
        stores = [TrustStore() for _ in h.nodes]
        keys = [KeyService(n, f, m, s) for n, f, m, s in zip(h.nodes, h.floods, h.neighbors, stores)]
        relay, target = (node.ctx.identity for node in h.nodes[1:])
        async with h.running():
            assert stores[0].get(relay.node_id).trust == "unverified"
            assert keys[0].resolve_pubkey(target.node_id) is None
            first = asyncio.create_task(keys[0].resolve(target.node_id, timeout_s=2))
            second = asyncio.create_task(keys[0].resolve(target.node_id, timeout_s=2))
            await h.advance(1)
            assert await first == await second == target.public_key
            assert stores[0].get(target.node_id).trust == "unverified"
            record = json.dumps({
                "version": 1, "alias": "target", "node_id": target.node_id.hex(),
                "public_key": target.public_key.hex(),
            })
            assert keys[0].import_qr(record).trust == "verified"
        assert sum(e["type"] == "KEY_REQUEST" for e in h.events(0, "TX")) == 1
        assert [(e["via"], e["trust"]) for e in h.events(0, "KEY_LEARNED")
                if e["peer"] == target.node_id.hex()] == [("reply", "unverified"), ("qr", "verified")]

    asyncio.run(scenario())


def test_wrong_binding_is_dropped_and_resolution_can_retry(wp8_network):
    async def scenario():
        h = wp8_network(3, 4)
        h.net.set_link("n0", "n1")
        requester, relay, target = h.nodes
        service = KeyService(requester, h.floods[0], h.neighbors[0], TrustStore())
        async with h.running():
            pending = asyncio.create_task(service.resolve(target.ctx.identity.node_id, timeout_s=1))
            await h.advance(0.2)
            reply = build_envelope(
                relay.ctx.identity, relay.next_sequence(), MsgType.KEY_REPLY,
                bytes(32), ttl=4, recipient=requester.ctx.identity.node_id,
            )
            h.floods[1].submit(reply)
            await h.advance(1)
            with pytest.raises(TimeoutError):
                await pending
            assert service.resolve_pubkey(target.ctx.identity.node_id) is None
            pending = asyncio.create_task(service.resolve(target.ctx.identity.node_id, timeout_s=1))
            await h.advance(0.2)
            answer = build_envelope(
                relay.ctx.identity, relay.next_sequence(), MsgType.KEY_REPLY,
                target.ctx.identity.public_key, ttl=4, recipient=requester.ctx.identity.node_id,
            )
            h.floods[1].submit(answer)
            await h.advance(0.2)
            assert pending.result() == target.ctx.identity.public_key
        assert any(e["reason"] == "BAD_SIG" and e["mid"] == reply.msg_id.hex()
                   for e in h.events(0, "DROP"))

    asyncio.run(scenario())


def test_node_shutdown_releases_pending_resolution(wp8_network):
    async def scenario():
        h = wp8_network(2, 4)
        service = KeyService(h.nodes[0], h.floods[0], h.neighbors[0], TrustStore())
        async with h.running():
            target = h.nodes[1].ctx.identity.node_id
            waiting = asyncio.create_task(service.resolve(target, timeout_s=60))
            await h.advance(0.1)
            assert not waiting.done()
        with pytest.raises(asyncio.CancelledError):
            await waiting

    asyncio.run(scenario())
