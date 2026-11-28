"""Re-offer scheduler (WP7, design 5.4, decision D4). Original implementation: Abdullah (branch WP7).

Retransmits buffered messages on a timer with exponential backoff and when a
new neighbor appears, and purges a text once its recipient's ACK is overheard.
At most ``max_per_tick`` messages go out per tick, so that a full buffer does
not exceed the receivers' per-transmitter rate limit.

ACKs are never purged by anything, so they are limited: ACK_TIMER_ATTEMPTS on
the timer and ACK_ENCOUNTERS for new neighbors over the whole life of the entry.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from lifeline.protocol.crypto import node_id_of
from lifeline.protocol.envelope import Envelope, MsgType
from lifeline.runtime.clock import Clock
from lifeline.runtime.config import NodeConfig
from lifeline.runtime.eventlog import EventLogger
from lifeline.services.store import MessageRecord, MessageStore


ACK_TIMER_ATTEMPTS = 2
ACK_ENCOUNTERS = 5


class ReofferScheduler:
    def __init__(
        self,
        config: NodeConfig,
        clock: Clock,
        store: MessageStore,
        logger: EventLogger,
        submit_to_flood: Callable[[Envelope], None],
        on_expire_check: Callable[[float], None] | None = None,
        tick_interval_s: float = 1.0,
        max_per_tick: int = 10,
    ) -> None:
        self.config = config
        self.clock = clock
        self.store = store
        self.logger = logger
        self.submit_to_flood = submit_to_flood
        self.on_expire_check = on_expire_check
        self.tick_interval_s = tick_interval_s
        self.max_per_tick = max_per_tick

    def _max_attempts(self, envelope: Envelope) -> int:
        limit = self.config.reoffer_max_attempts
        return min(limit, ACK_TIMER_ATTEMPTS) if envelope.msg_type == MsgType.ACK else limit

    def _delay(self, record: MessageRecord) -> float:
        attempts = record.reoffer_attempts
        if attempts >= self._max_attempts(record.envelope):
            return math.inf
        return self.config.reoffer_initial_s * self.config.reoffer_factor ** attempts

    def step(self) -> int:
        """One tick: expire old entries, then re-offer what is due. Returns the number sent."""
        now = self.clock.now()
        self.store.purge_expired(now)
        if self.on_expire_check is not None:
            self.on_expire_check(now)

        def order(record: MessageRecord) -> tuple[int, float]:
            priority = record.envelope.priority if self.store.use_priorities else 0
            return (priority, record.next_reoffer_time)

        sent = 0
        for record in sorted(self.store.due(now), key=order):
            if sent >= self.max_per_tick:
                break
            if record.trigger == "timer" and record.reoffer_attempts >= self._max_attempts(record.envelope):
                record.next_reoffer_time = math.inf
                continue
            record.reoffer_attempts += 1
            record.next_reoffer_time = now + self._delay(record)
            self.submit_to_flood(record.envelope)
            self.logger.log("REOFFER", mid=record.envelope.msg_id,
                            attempt=record.reoffer_attempts, trigger=record.trigger)
            record.trigger = "timer"
            sent += 1
        return sent

    async def run(self) -> None:
        while True:
            await self.clock.sleep(self.tick_interval_s)
            self.step()

    def on_new_neighbor(self, _peer: object = None) -> None:
        """Store-carry-forward: buffered messages become due, with fresh attempts (not ACKs)."""
        if self.config.reoffer_max_attempts <= 0:
            return
        now = self.clock.now()
        for record in self.store.messages.values():
            if record.envelope.msg_type != MsgType.ACK:
                record.reoffer_attempts = 0
            elif record.trigger != "encounter":  # not already waiting to be sent
                if record.encounters >= ACK_ENCOUNTERS:
                    continue
                record.encounters += 1
            record.next_reoffer_time = now
            record.trigger = "encounter"

    def on_neighbor_rebroadcast(self, sender_pubkey: bytes, seq_num: int) -> None:
        """A neighbor was heard sending a message we hold: postpone our next re-offer.

        Attempts are not reset, otherwise two holders would keep each other
        re-offering until the message expires.
        """
        record = self.store.get_record((sender_pubkey, seq_num))
        if record is None or record.trigger == "encounter" or record.next_reoffer_time == math.inf:
            return
        record.next_reoffer_time = max(record.next_reoffer_time,
                                       self.clock.now() + self._delay(record))

    def on_ack_overheard(self, ack: Envelope) -> bool:
        """Purge a buffered text, but only for an ACK signed by that text's recipient."""
        if ack.msg_type != MsgType.ACK or len(ack.payload) != 8:
            return False
        text = self.store.get_by_mid(ack.payload)
        if (text is None or text.msg_type != MsgType.TEXT
                or text.recipient_node_id != node_id_of(ack.sender_pubkey)
                or ack.recipient_node_id != node_id_of(text.sender_pubkey)):
            return False
        self.store.remove_by_mid(ack.payload)
        return True
