import pytest

from lifeline.protocol.crypto import identity_from_seed
from lifeline.services.trust import TrustStore


def test_trust_upgrade_and_pinning(caplog):
    store = TrustStore()
    first = identity_from_seed(bytes(32))
    second = identity_from_seed(b"b" * 32)
    contact, changed = store.learn(first.node_id, first.public_key, via="hello")
    assert (contact.trust, changed) == ("unverified", True)
    assert store.learn(first.node_id, first.public_key, via="reply") == (contact, False)
    verified, changed = store.learn(first.node_id, first.public_key, via="qr", alias="relay")
    assert (verified.trust, changed) == ("verified", True)
    assert store.learn(first.node_id, first.public_key, via="hello") == (verified, False)
    with pytest.raises(ValueError, match="pinned"):
        store.learn(first.node_id, second.public_key, via="reply")
    with pytest.raises(ValueError, match="alias"):
        store.learn(second.node_id, second.public_key, via="qr", alias="relay")
    assert store.get(first.node_id) == verified
    assert store.get(second.node_id) is None
    assert len(caplog.records) == 2
