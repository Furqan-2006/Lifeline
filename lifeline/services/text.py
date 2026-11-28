"""Text service (WP7): sealed texts, retention and end-to-end ACK.

Original implementation: Abdullah (branch WP7).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from lifeline.protocol.codec import DEFAULT_PRIORITY, build_envelope
from lifeline.protocol.crypto import Identity, node_id_of, open_msg, seal
from lifeline.protocol.envelope import (
    BASE_HEADER_FORMAT,
    LIFELINE_VERSION,
    MAX_PAYLOAD_LEN,
    Envelope,
    MsgType,
    compute_msg_id,
)
from lifeline.runtime.clock import Clock
from lifeline.runtime.config import NodeConfig
from lifeline.runtime.eventlog import EventLogger
from lifeline.services.store import MessageStore

POLY1305_TAG_LEN = 16


def text_aad(msg_id: bytes, seq: int, sender_pubkey: bytes, recipient: bytes,
             payload_len: int, priority: int, version: int = LIFELINE_VERSION) -> bytes:
    """C1.5 associated data: header bytes 0 to 64 without the TTL byte."""
    header = BASE_HEADER_FORMAT.pack(version, MsgType.TEXT, priority, 0, msg_id, seq,
                                     sender_pubkey, recipient, payload_len)
    return header[:3] + header[4:]


@dataclass(slots=True)
class RetainedText:
    recipient_node_id: bytes
    created_at: float


class TextService:
    def __init__(
        self,
        identity: Identity,
        config: NodeConfig,
        clock: Clock,
        store: MessageStore,
        logger: EventLogger,
        next_sequence: Callable[[], int],
        submit_to_flood: Callable[[Envelope], None],
        on_text_received: Callable[[bytes, str], None] | None = None,
    ) -> None:
        self.identity = identity
        self.config = config
        self.clock = clock
        self.store = store
        self.logger = logger
        self.next_sequence = next_sequence  # one counter per sender, shared with HELLO and SOS
        self.submit_to_flood = submit_to_flood
        self.on_text_received = on_text_received
        self.retained: dict[bytes, RetainedText] = {}  # msg_id -> outgoing text not yet ACKed

    def send_text(self, recipient_public_key: bytes, text: str) -> bytes:
        """Seal, sign, retain and send a text. Returns its message ID."""
        plaintext = text.encode("utf-8")
        length = len(plaintext) + POLY1305_TAG_LEN
        if length > MAX_PAYLOAD_LEN:
            raise ValueError(f"text too long: {len(plaintext)} bytes, at most "
                             f"{MAX_PAYLOAD_LEN - POLY1305_TAG_LEN}")
        recipient = node_id_of(recipient_public_key)
        seq = self.next_sequence()
        msg_id = compute_msg_id(self.identity.public_key, seq)
        aad = text_aad(msg_id, seq, self.identity.public_key, recipient, length,
                       DEFAULT_PRIORITY[MsgType.TEXT])
        ephemeral, nonce, ciphertext = seal(recipient_public_key, plaintext, aad)
        envelope = build_envelope(self.identity, seq, MsgType.TEXT, ciphertext,
                                  ttl=self.config.default_ttl, recipient=recipient,
                                  ephemeral_pubkey=ephemeral, nonce=nonce)

        now = self.clock.now()
        self.retained[msg_id] = RetainedText(recipient, now)
        self.logger.log("TEXT_SEND", mid=msg_id, recipient=recipient, size=len(plaintext))
        self.store.put(envelope, now)
        self.submit_to_flood(envelope)
        return msg_id

    def on_deliver(self, env: Envelope) -> None:
        """Called by the flood engine for verified messages. Ignores other types."""
        if env.recipient_node_id != self.identity.node_id:
            return
        if env.msg_type == MsgType.TEXT:
            self._on_text(env)
        elif env.msg_type == MsgType.ACK:
            self._on_ack(env)

    def _on_text(self, env: Envelope) -> None:
        if env.ephemeral_pubkey is None or env.nonce is None:
            return
        aad = text_aad(env.msg_id, env.seq_num, env.sender_pubkey, env.recipient_node_id,
                       env.payload_len, env.priority, env.version)
        plaintext = open_msg(self.identity, env.ephemeral_pubkey, env.nonce, env.payload, aad)
        if plaintext is None:
            return  # not authentic: no ACK
        sender = node_id_of(env.sender_pubkey)
        if self.on_text_received is not None:
            self.on_text_received(sender, plaintext.decode("utf-8", errors="replace"))

        ack = build_envelope(self.identity, self.next_sequence(), MsgType.ACK, env.msg_id,
                             ttl=self.config.default_ttl, recipient=sender)
        self.store.put(ack, self.clock.now())  # kept, so a lost ACK is offered again
        self.submit_to_flood(ack)

    def _on_ack(self, env: Envelope) -> None:
        retained = self.retained.get(env.payload)
        if retained is None or retained.recipient_node_id != node_id_of(env.sender_pubkey):
            return
        del self.retained[env.payload]
        self.store.remove_by_mid(env.payload)
        self.logger.log("ACK_RX", mid=env.payload)
        self.logger.log("TEXT_END", mid=env.payload, outcome="delivered")

    def expire_retained(self, now: float) -> None:
        for mid, text in list(self.retained.items()):
            if now - text.created_at > self.config.retention_s:
                del self.retained[mid]
                self.logger.log("TEXT_END", mid=mid, outcome="expired")
