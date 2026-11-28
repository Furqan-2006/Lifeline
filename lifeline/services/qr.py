"""Parse a versioned contact record from decoded QR text."""

import json
import re

from lifeline.services.trust import validate_binding


def parse_contact(record: str) -> tuple[str, bytes, bytes]:
    data = json.loads(record)
    if not isinstance(data, dict) or set(data) != {"version", "alias", "node_id", "public_key"}:
        raise ValueError("invalid QR contact fields")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("unsupported QR contact version")
    alias, node_hex, key_hex = data["alias"], data["node_id"], data["public_key"]
    if not isinstance(alias, str) or not alias.strip():
        raise ValueError("contact alias must be nonempty")
    if not isinstance(node_hex, str) or re.fullmatch("[0-9a-f]{32}", node_hex) is None:
        raise ValueError("expected a lowercase hexadecimal NodeID")
    if not isinstance(key_hex, str) or re.fullmatch("[0-9a-f]{64}", key_hex) is None:
        raise ValueError("expected a lowercase hexadecimal public key")
    node_id, public_key = bytes.fromhex(node_hex), bytes.fromhex(key_hex)
    validate_binding(node_id, public_key)
    return alias, node_id, public_key
