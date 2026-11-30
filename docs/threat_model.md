# Lifeline: threat model

_Draft, 28 November. Covers the code at tag `eval-freeze` plus the WP15 attack options. Emulator results for the attack experiments are not filled in yet (section 5)._

## 1. Setting and assets

Lifeline nodes relay messages for strangers over a shared radio channel, with no server and no central authority. We protect:

| Asset | Goal |
|---|---|
| Text contents | Only the recipient can read them |
| Message origin and integrity | A message cannot be forged or altered in someone else's name |
| Delivery | Texts and SOS beacons still arrive when some nodes misbehave |
| Network capacity | One node cannot easily exhaust the airtime or buffers of others |

SOS contents and location are deliberately **not** confidential.

## 2. Attacker

The attacker is within radio range of some nodes. They can hear every frame there, send any bytes, replay captured frames, and run modified Lifeline software with as many identities as they like. They cannot break Ed25519, X25519 or ChaCha20-Poly1305, and have not stolen another node's private key unless stated.

## 3. Defended

| Threat | Mechanism | Evidence | What remains |
|---|---|---|---|
| Forged message in another node's name | Ed25519 signature over every field except TTL | WP11 demo: 4 `BAD_SIG` drops, 0 deliveries | Nothing, while the private key is safe |
| Relay alters a text | Signature, and authenticated encryption bound to the header | `tests/test.py` (tampered frames and wrong associated data fail) | A relay can still discard it |
| Relay reads a text | One-time X25519 key per text, sealed to the recipient | `tests/test.py` (only the recipient can open) | Sender, recipient and size are visible |
| Replay of a captured message | Per-sender window of 1024 sequence numbers | WP11 demo: 10 drops after the replay, 0 double deliveries | See section 4, windows are held in memory |
| Stranger purges a buffered text with a fake ACK | A relay purges only on an ACK signed by that text's recipient | `tests/test_wp7.py` | None known |
| Wrong public key offered for a NodeID | NodeID is the hash of the key, and replies are checked against it | `tests/test_wp8_keys.py` | Does not prove which person owns the NodeID |
| SOS flood from one identity | One accepted beacon per origin per 10 s, and 20 frames per second per neighbor | Section 5 | Many identities (section 4) |
| Old SOS beacons filling buffers | Only the latest SOS of each sender is buffered | `tests/test_wp7.py` | Many identities |

A cancel is limited separately from beacons. Sharing one limit meant a cancel sent within 10 s of a beacon was dropped everywhere and the SOS never stopped; the WP11 demo exposed this and it was fixed.

## 4. Not defended

| Threat | Why | Effect | Possible remedy |
|---|---|---|---|
| **Sybil: many identities** | Identities are free and limits are per identity or per neighbor | An SOS flood bypasses the per-origin limit; buffers can be filled | Admission control, which needs some trust anchor |
| **Dropping relays** | A node cannot be forced to forward | Lower delivery and longer delays (section 5) | Flooding and re-offer give redundancy only |
| **Jamming** | Radio layer, outside the design | No delivery in the jammed area | None in software |
| **Text flood from one identity** | Only SOS has a per-origin limit | Buffers and airtime consumed, up to the per-neighbor rate | Per-origin limit for all types |
| **Replayed HELLO** | HELLOs are verified but not checked for freshness | A departed neighbor appears to be present | Apply the sequence window to HELLO |
| **Replay after a restart** | Replay windows are not saved to disk | An old message can be accepted once more | Persist the windows |
| **Raised TTL** | TTL is unsigned so relays can lower it | A captured message travels further than intended | Bounded by duplicate checks and rate limits |
| **Spoofed transmitter address** | The per-neighbor limit trusts the source address | The limit can be avoided or aimed at another node | Per-hop authentication |
| **Reused message ID** | Receivers do not check that the ID matches sender and sequence | A signed message can carry another message's ID and confuse buffer lookup and logs | Reject mismatched IDs on decode |
| **Impersonation at first contact** | Keys learned over the air are trusted on first use | An attacker can pose as a person under a new NodeID | In-person QR exchange (implemented, not used in the runs) |
| **Stolen private key** | No revocation without a central authority | The thief can impersonate the node and read texts sent to it, including captured ones | Key rotation and forward secrecy |
| **Traffic analysis** | Headers are in clear | Reveals who talks to whom and when | Out of scope |
| **Location exposure through SOS** | By design | Anyone in range learns the position | Accepted emergency trade-off |

## 5. Attack experiments (WP15)

Relay variant, 30 nodes, 10% receiver loss, same seeds as the evaluation runs, which serve as controls.

- **Dropping relays:** 3 of the 30 nodes accept messages and never forward them.
- **SOS flood:** one handheld sends 10 validly signed beacons per second from 60 s to 840 s, with rate limits on and with all rate limits off.

| Run | Seeds | Delivery | Median latency | P95 latency | Genuine SOS reach | Flood reach | Total TX | Rate-limit drops |
|---|---|---|---|---|---|---|---|---|
| No attack (control) | | | | | | | | |
| Dropping relays | | | | | | | | |
| Flood, rate limits on | | | | | | | | |
| Flood, rate limits off | | | | | | | | |

_Fill from `python3 -m analysis.security <run directories>`, then add what each defense did and did not stop._

## 6. Limits of this evidence

- Contacts in emulation are seeded: every node derives keys from the run seed and node name. This is **not** secure and exists only to make runs repeatable.
- All contacts are "unverified" in the runs; the scenario's verified pairs are not used.
- The radio is emulated. Jamming, collisions under heavy load and address spoofing were not tested.
- Attack results come from a small number of seeds and should be read as illustrative.
