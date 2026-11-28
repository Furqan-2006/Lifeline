"""Bounded message store (WP7, contract C2.5). Original implementation: Abdullah (branch WP7).

Messages are keyed by (sender public key, sequence number). The store writes
BUF_PUT and BUF_EVICT itself (C3), so every user of it is logged the same way.
"""

from __future__ import annotations

from lifeline.protocol.envelope import MSG_TYPE_NAMES, Envelope, MsgType
from lifeline.runtime.eventlog import EventLogger

MessageKey = tuple[bytes, int]


class MessageRecord:
    __slots__ = ("envelope", "received_at", "reoffer_attempts", "next_reoffer_time", "trigger",
                 "encounters")

    def __init__(self, envelope: Envelope, now: float, next_reoffer_time: float) -> None:
        self.envelope = envelope
        self.received_at = now
        self.reoffer_attempts = 0
        self.next_reoffer_time = next_reoffer_time
        self.trigger = "timer"  # why the next re-offer happens: "timer" or "encounter"
        self.encounters = 0  # encounter re-offers scheduled so far (limited for ACKs)


class MessageStore:
    def __init__(
        self,
        capacity: int = 200,
        retention_s: float = 1800.0,
        use_priorities: bool = True,
        reoffer_initial_s: float = 5.0,
        logger: EventLogger | None = None,
    ) -> None:
        self.capacity = capacity
        self.retention_s = retention_s
        self.use_priorities = use_priorities
        self.reoffer_initial_s = reoffer_initial_s
        self._logger = logger
        self.messages: dict[MessageKey, MessageRecord] = {}
        self._by_mid: dict[bytes, MessageKey] = {}  # for ACKs, which name a message ID

    def contains(self, key: MessageKey) -> bool:
        return key in self.messages

    def get(self, key: MessageKey) -> Envelope | None:
        record = self.messages.get(key)
        return record.envelope if record else None

    def get_record(self, key: MessageKey) -> MessageRecord | None:
        return self.messages.get(key)

    def get_by_mid(self, mid: bytes) -> Envelope | None:
        key = self._by_mid.get(mid)
        return None if key is None else self.get(key)

    def put(self, envelope: Envelope, now: float) -> list[MessageKey]:
        """Store the message. Returns the keys of the messages it replaced or evicted.

        Only the latest SOS of each sender is kept: a newer one (including a
        cancel) replaces the older, and an older one arriving late is ignored.

        When full: with priorities, evict the lowest priority (highest number),
        oldest first, and refuse an incoming message that is worse than all of
        them; without priorities (baseline), evict the oldest.
        """
        key = (envelope.sender_pubkey, envelope.seq_num)
        if key in self.messages or self.capacity <= 0:
            return []

        evicted: list[MessageKey] = []
        if envelope.msg_type == MsgType.SOS:
            held = [k for k, r in self.messages.items()
                    if k[0] == envelope.sender_pubkey and r.envelope.msg_type == MsgType.SOS]
            if any(seq > envelope.seq_num for _, seq in held):
                return []
            for old in held:
                self.remove(old)
                evicted.append(old)

        if len(self.messages) >= self.capacity:
            def badness(item: tuple[MessageKey, MessageRecord]) -> tuple[int, float]:
                record = item[1]
                return (record.envelope.priority if self.use_priorities else 0, -record.received_at)

            worst_key, worst = max(self.messages.items(), key=badness)
            if self.use_priorities and envelope.priority > worst.envelope.priority:
                return []
            self.remove(worst_key)
            evicted.append(worst_key)

        self.messages[key] = MessageRecord(envelope, now, now + self.reoffer_initial_s)
        self._by_mid[envelope.msg_id] = key
        self._log("BUF_PUT", envelope)
        return evicted

    def remove(self, key: MessageKey) -> Envelope | None:
        record = self.messages.pop(key, None)
        if record is None:
            return None
        self._by_mid.pop(record.envelope.msg_id, None)
        self._log("BUF_EVICT", record.envelope)
        return record.envelope

    def remove_by_mid(self, mid: bytes) -> Envelope | None:
        key = self._by_mid.get(mid)
        return None if key is None else self.remove(key)

    def purge_expired(self, now: float) -> list[Envelope]:
        expired = [k for k, r in self.messages.items() if now - r.received_at > self.retention_s]
        return [env for env in map(self.remove, expired) if env is not None]

    def due(self, now: float) -> list[MessageRecord]:
        return [r for r in self.messages.values() if now >= r.next_reoffer_time]

    def _log(self, event: str, envelope: Envelope) -> None:
        if self._logger is not None:
            self._logger.log(event, mid=envelope.msg_id,
                             type=MSG_TYPE_NAMES.get(envelope.msg_type, str(envelope.msg_type)),
                             buffer_size=len(self.messages))
