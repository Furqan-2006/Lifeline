import json

import pytest

from lifeline.protocol.crypto import identity_from_seed
from lifeline.services.qr import parse_contact


def test_qr_requires_version_lengths_and_matching_binding():
    identity = identity_from_seed(bytes(32))
    data = dict(
        version=1, alias="relay", node_id=identity.node_id.hex(), public_key=identity.public_key.hex()
    )
    assert parse_contact(json.dumps(data)) == ("relay", identity.node_id, identity.public_key)
    for patch in (
        {"version": True}, {"node_id": "x" * 32}, {"public_key": "00"},
        {"public_key": "00" * 32}, {"alias": " "},
    ):
        with pytest.raises(ValueError):
            parse_contact(json.dumps(data | patch))
