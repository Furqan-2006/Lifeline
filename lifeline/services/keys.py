"""WP8 key discovery over verified flood delivery."""

import asyncio
import math

from lifeline.protocol.codec import build_envelope
from lifeline.protocol.crypto import Identity, node_id_of
from lifeline.protocol.envelope import BROADCAST, Envelope, MsgType
from lifeline.runtime.node import Node
from lifeline.services.flood import FloodEngine
from lifeline.services.neighbors import Neighbor, NeighborManager
from lifeline.services.qr import parse_contact
from lifeline.services.trust import Contact, Source, TrustStore


class KeyService:
    def __init__(
        self, node: Node, flood: FloodEngine, neighbors: NeighborManager, store: TrustStore
    ) -> None:
        identity = node.ctx.identity
        if not isinstance(identity, Identity):
            raise ValueError("key service requires a protocol identity")
        self._node = node
        self._identity = identity
        self._flood = flood
        self._store = store
        self._pending: dict[bytes, set[asyncio.Future[bytes]]] = {}
        flood.on_deliver(self.on_deliver)
        neighbors.on_new_neighbor(self.on_neighbor)
        for peer in neighbors.neighbors():
            self.on_neighbor(peer)

    def resolve_pubkey(self, node_id: bytes) -> bytes | None:
        if node_id == self._identity.node_id:
            return self._identity.public_key
        return self._store.resolve_pubkey(node_id)

    async def resolve(self, node_id: bytes, *, timeout_s: float) -> bytes:
        if len(node_id) != 16 or node_id == BROADCAST:
            raise ValueError("key resolution requires a non-broadcast 16-byte NodeID")
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("key resolution requires a finite positive timeout")
        cached = self.resolve_pubkey(node_id)
        if cached is not None:
            return cached

        waiter = asyncio.get_running_loop().create_future()
        waiters = self._pending.setdefault(node_id, set())
        first = all(waiter.done() for waiter in waiters)
        waiters.add(waiter)
        clock = self._node.ctx.clock
        deadline = clock.now() + timeout_s

        async def expire() -> None:
            await clock.sleep(max(0, deadline - clock.now()))
            if not waiter.done():
                waiter.set_exception(TimeoutError(f"no key for {node_id.hex()}"))

        def cancel_waiter_on_shutdown(timer: asyncio.Task) -> None:
            if timer.cancelled():
                waiter.cancel()

        timer = self._node.spawn(expire(), "key-resolution-timeout")
        timer.add_done_callback(cancel_waiter_on_shutdown)
        try:
            if first:
                self._send(MsgType.KEY_REQUEST, node_id, BROADCAST)
            return await waiter
        finally:
            timer.cancel()
            waiters.discard(waiter)
            if not waiters:
                del self._pending[node_id]

    def import_qr(self, record: str) -> Contact:
        alias, node_id, key = parse_contact(record)
        return self._learn(node_id, key, "qr", alias=alias)

    def on_neighbor(self, peer: Neighbor) -> None:
        self._learn(peer.node_id, peer.public_key, "hello")

    def on_deliver(self, env: Envelope) -> None:
        if env.msg_type == MsgType.KEY_REQUEST and env.recipient_node_id == BROADCAST:
            if len(env.payload) == 16:
                key = self.resolve_pubkey(env.payload)
                if key is not None:
                    self._send(MsgType.KEY_REPLY, key, node_id_of(env.sender_pubkey))
        elif env.msg_type == MsgType.KEY_REPLY and env.recipient_node_id == self._identity.node_id:
            if len(env.payload) != 32:
                return
            target = node_id_of(env.payload)
            if any(not waiter.done() for waiter in self._pending.get(target, ())):
                self._learn(target, env.payload, "reply")
            elif self.resolve_pubkey(target) is None and any(
                not waiter.done() for waiters in self._pending.values() for waiter in waiters
            ):
                self._node.ctx.log.drop(reason="BAD_SIG", mid=env.msg_id)

    def _learn(
        self, node_id: bytes, key: bytes, via: Source, *, alias: str | None = None
    ) -> Contact:
        contact, changed = self._store.learn(node_id, key, via=via, alias=alias)
        if changed:
            self._node.ctx.log.log("KEY_LEARNED", peer=node_id, via=via, trust=contact.trust)
        for waiter in self._pending.get(node_id, ()):
            if not waiter.done():
                waiter.set_result(contact.public_key)
        return contact

    def _send(self, msg_type: int, payload: bytes, recipient: bytes) -> None:
        self._flood.submit(build_envelope(
            self._identity, self._node.next_sequence(), msg_type, payload,
            ttl=self._node.ctx.config.default_ttl, recipient=recipient,
        ))
