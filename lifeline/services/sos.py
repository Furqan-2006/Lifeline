"""WP8 SOS origin and receiver state for C1.4 and D6."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import struct

from lifeline.protocol.codec import build_envelope
from lifeline.protocol.crypto import Identity, node_id_of
from lifeline.protocol.envelope import BROADCAST, Envelope, MsgType
from lifeline.runtime.node import Node
from lifeline.services.flood import FloodEngine

_HEADER = struct.Struct(">iiB")
_SCALE = 10_000_000
_NOTE_LIMIT = 64
_ACTIVE, _CANCEL = 0, 1


@dataclass(frozen=True, slots=True)
class SosState:
    sender: bytes
    seq_num: int
    mid: bytes
    latitude: float
    longitude: float
    status: int
    note: str


class SosService:
    def __init__(
        self, node: Node, flood: FloodEngine, position: Callable[[], tuple[float, float]]
    ) -> None:
        identity = node.ctx.identity
        if not isinstance(identity, Identity):
            raise ValueError("SOS service requires a protocol identity")
        self._node = node
        self._identity = identity
        self._flood = flood
        self._position = position
        self._timer: asyncio.Task | None = None
        self._states: dict[bytes, SosState] = {}
        self._note = b""
        self._last_position = (0, 0)
        self._flood.on_deliver(self.on_deliver)

    def start(self, note: str = "") -> bytes:
        if self._timer is not None and not self._timer.done():
            return self._states[self._identity.node_id].mid
        encoded_note = note.encode("utf-8")
        if len(encoded_note) > _NOTE_LIMIT:
            raise ValueError("SOS note exceeds 64 UTF-8 bytes")
        position = self._sample_position()
        self._note = encoded_note
        self._last_position = position
        mid = self._send(_ACTIVE)
        interval = self._node.ctx.config.sos_repeat_interval_s
        self._timer = self._node.every(interval, self._repeat, start_offset_s=interval)
        return mid

    def cancel(self) -> bytes | None:
        if self._timer is None or self._timer.done():
            return None
        self._timer.cancel()
        self._timer = None
        return self._send(_CANCEL)

    def latest(self, sender: bytes) -> SosState | None:
        return self._states.get(sender)

    def on_deliver(self, env: Envelope) -> None:
        if env.msg_type != MsgType.SOS or env.recipient_node_id != BROADCAST:
            return
        if not _HEADER.size <= len(env.payload) <= _HEADER.size + _NOTE_LIMIT:
            return
        latitude, longitude, status = _HEADER.unpack_from(env.payload)
        if status not in (_ACTIVE, _CANCEL) or not (
            abs(latitude) <= 90 * _SCALE and abs(longitude) <= 180 * _SCALE
        ):
            return
        try:
            note = env.payload[_HEADER.size:].decode("utf-8")
        except UnicodeDecodeError:
            return
        sender = node_id_of(env.sender_pubkey)
        previous = self.latest(sender)
        if previous is None or env.seq_num > previous.seq_num:
            self._states[sender] = SosState(
                sender, env.seq_num, env.msg_id, latitude / _SCALE, longitude / _SCALE, status, note
            )

    def _sample_position(self) -> tuple[int, int]:
        latitude, longitude = self._position()
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("SOS position is outside latitude or longitude bounds")
        return round(latitude * _SCALE), round(longitude * _SCALE)

    def _repeat(self) -> None:
        self._last_position = self._sample_position()
        self._send(_ACTIVE)

    def _send(self, status: int) -> bytes:
        env = build_envelope(
            self._identity, self._node.next_sequence(), MsgType.SOS,
            _HEADER.pack(*self._last_position, status) + self._note,
            ttl=self._node.ctx.config.default_ttl,
        )
        self.on_deliver(env)
        self._flood.submit(env)
        self._node.ctx.log.log("SOS_STATE", mid=env.msg_id, status="active" if status == _ACTIVE else "cancel")
        return env.msg_id
