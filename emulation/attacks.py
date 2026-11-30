"""Attackers run by an ordinary node: forged and replayed messages (WP11), SOS flood (WP15).

The dropping relay of WP15 is ``FloodEngine.forwarding = False``.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from lifeline.protocol.codec import build_envelope
from lifeline.protocol.envelope import Envelope, MsgType, compute_msg_id

_log = logging.getLogger("lifeline.attack")
_FORGED_SEQ = 900_000  # far from any real sequence number


def forge(node, victim_public_key: bytes) -> None:
    """Send an SOS claiming to come from the victim, signed with our own key."""
    own = build_envelope(node.ctx.identity, _FORGED_SEQ, MsgType.SOS, bytes(9),
                         ttl=node.config.default_ttl)
    fake = replace(own, sender_pubkey=victim_public_key,
                   msg_id=compute_msg_id(victim_public_key, _FORGED_SEQ))
    _log.warning("ATTACK forge mid=%s", fake.msg_id.hex())
    node.transmit(fake)


def start_sos_flood(node, flood, rate: float, duration_s: float) -> None:
    """Send fresh, validly signed SOS beacons from this identity, ``rate`` per second."""

    async def run() -> None:
        _log.warning("ATTACK sos flood at %.1f per second for %.0f s", rate, duration_s)
        for _ in range(int(rate * duration_s)):
            flood.submit(build_envelope(node.ctx.identity, node.next_sequence(), MsgType.SOS,
                                        bytes(9), ttl=node.config.default_ttl))
            await node.ctx.clock.sleep(1.0 / rate)

    node.spawn(run(), "sos-flood")


class Replayer:
    """Captures the first message the node accepts and sends it again on request."""

    def __init__(self, node, flood) -> None:
        self._node = node
        self._captured: Envelope | None = None
        flood.on_accept(self._capture)

    def _capture(self, envelope: Envelope) -> None:
        if self._captured is None:
            self._captured = envelope

    def replay(self) -> None:
        if self._captured is None:
            _log.warning("ATTACK replay: nothing captured")
            return
        _log.warning("ATTACK replay mid=%s", self._captured.msg_id.hex())
        self._node.transmit(self._captured)
