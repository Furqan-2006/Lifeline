"""WP8 contact bindings and trust transitions."""

from dataclasses import dataclass, replace
import logging
from typing import Literal

from lifeline.protocol.crypto import node_id_of

Source = Literal["hello", "reply", "qr"]
Trust = Literal["unverified", "verified"]
_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Contact:
    node_id: bytes
    public_key: bytes
    alias: str | None
    trust: Trust


def validate_binding(node_id: bytes, public_key: bytes) -> None:
    if len(node_id) != 16 or len(public_key) != 32 or node_id_of(public_key) != node_id:
        raise ValueError("public key does not match the NodeID")


class TrustStore:
    def __init__(self) -> None:
        self._contacts: dict[bytes, Contact] = {}
        self._aliases: dict[str, bytes] = {}

    def get(self, node_id: bytes) -> Contact | None:
        return self._contacts.get(node_id)

    def resolve_pubkey(self, node_id: bytes) -> bytes | None:
        contact = self.get(node_id)
        return contact.public_key if contact is not None else None

    def learn(
        self, node_id: bytes, public_key: bytes, *, via: Source, alias: str | None = None
    ) -> tuple[Contact, bool]:
        current = self.get(node_id)
        if current is not None and current.public_key != public_key:
            _log.warning("Rejected changed key for %s", node_id.hex())
            raise ValueError("pinned contact key changed")
        validate_binding(node_id, public_key)
        if via not in ("hello", "reply", "qr") or (alias is not None and via != "qr"):
            raise ValueError("invalid contact source or alias")
        if alias is not None:
            if not alias.strip():
                raise ValueError("contact alias must be nonempty")
            if self._aliases.get(alias, node_id) != node_id:
                _log.warning("Rejected changed NodeID for a pinned alias")
                raise ValueError("alias already belongs to another contact")
            if current is not None and current.alias not in (None, alias):
                _log.warning("Rejected alias replacement for %s", node_id.hex())
                raise ValueError("contact already has a different alias")

        if current is None:
            contact = Contact(node_id, public_key, alias, "verified" if via == "qr" else "unverified")
        elif via == "qr":
            contact = replace(current, trust="verified", alias=alias or current.alias)
        else:
            return current, False

        self._contacts[node_id] = contact
        if alias is not None:
            self._aliases[alias] = node_id
        return contact, current is None or current.trust != contact.trust
