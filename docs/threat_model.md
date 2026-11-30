# Lifeline: threat model

_30 November. Covers the code on `main`. The attack experiments in section 5 ran on `eval-freeze` plus the WP15 attack options (commit `a3f8df0`); their controls ran on `eval-freeze` (`73fdf7d`)._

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
| SOS flood from one identity | One accepted beacon per origin per 10 s (also a 20 frames per second per-neighbor limit) | Section 5: flood reach fell from 26 nodes to 0.25 | Neighbors of the flooder still receive and process every frame. Many identities (section 4) |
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

Relay variant, 30 nodes, 10% receiver loss, 900 s per run, seeds 1 to 3. Each attack uses the same nodes, movement, 30 texts and 3 SOS senders as the evaluation run with that seed, which is its control.

- **Dropping relays:** 3 of the 30 nodes accept and deliver messages but never forward them.
- **SOS flood:** one handheld sends 10 validly signed beacons per second from 60 s to 840 s (7,800 beacons), with rate limits on and with all rate limits off.

### 5.1 Results (mean of 3 seeds)

| Run | Texts acknowledged | Median / P95 latency | Genuine SOS reach (of 29) | Flood beacon reach (of 29) | Total transmissions | Transmissions without the flooder | Busiest node other than the flooder |
|---|---|---|---|---|---|---|---|
| No attack (control) | 100% | 0.18 / 27 s | 26.7 | none | 25,200 | 25,200 | 920 |
| Dropping relays | 96.7% | 13 / 192 s | 24.2 | none | 24,000 | 24,000 | 910 |
| Flood, rate limits on | 100% | 0.16 / 27 s | 27.1 | **0.25** | 36,600 | 27,900 | 1,060 |
| Flood, rate limits off | 100% | 0.18 / 36 s | 28.0 | **26.0** | 205,000 | 196,000 | 7,980 |

Latency is from send to delivery. The flooder's own transmissions (about 8,700 per run) happen with or without limits.

### 5.2 Dropping relays, by seed

| Seed | Droppers | Texts acknowledged | Median / P95 latency | Genuine SOS reach |
|---|---|---|---|---|
| 1 | n03, n06, n28 | 27 of 30 | 39.6 / 451 s | 19.4 |
| 2 | n13, n15, n21 | 30 of 30 | 0.14 / 47 s | 26.5 |
| 3 | n11, n14, n30 | 30 of 30 | 0.20 / 77 s | 26.8 |

**The effect depends heavily on which nodes drop.** In two seeds every text still arrived and median latency stayed close to the control, with a longer tail in seed 2. In seed 1, three texts (n10 to n07, n07 to n23, n24 to n19) were never delivered, delays grew from fractions of a second to tens of seconds, and one node was never reached by any beacon of a genuine SOS sender.

- **What held:** flooding over several routes, with re-offer and store-carry-forward, delivered 87 of 90 texts.
- **What did not:** nothing detects or avoids a dropping node. Where the topology offers no other route, delivery waits for movement or fails.

### 5.3 SOS flood

- **What the limits stopped:** a flood beacon reached 0.25 nodes on average instead of 26. Transmissions by other nodes stayed about 11% above the control; without limits they were about 7.8 times the control, and the busiest honest node sent about 7.5 times more than with limits.
- **Genuine traffic:** with limits on, every text was acknowledged and genuine SOS reach was unaffected.
- **What the limits did not stop:** the flooder still transmits, so its neighbors spend airtime and processing on every frame. The limit is per identity, so an attacker with many identities is not stopped.
- **What this test did not show:** even without limits, no text was lost and genuine SOS reach did not fall. A flood of 10 beacons per second did not saturate the emulated network, so the benefit measured here is saved airtime and load, not rescued messages. All rate limit drops in these runs were SOS beacons, so the per-neighbor limit was not exercised.
- **Cost of the limit:** about 40 to 100 genuine SOS beacons per run were rejected, in the control and the flood runs alike, because a late re-offered beacon can make the next one look too soon. Every genuine SOS sender still reached all 29 other nodes at some point in each flood and control run.

Old beacons do not fill buffers in either case, because only the latest SOS of each sender is kept.

## 6. Limits of this evidence

- Contacts in emulation are seeded: every node derives keys from the run seed and node name. This is **not** secure and exists only to make runs repeatable.
- All contacts are "unverified" in the runs; the scenario's verified pairs are not used.
- The radio is emulated. Jamming, collisions under heavy load and address spoofing were not tested.
- Attack results come from three seeds, one flood rate and one dropping fraction, and should be read as illustrative.
- One flood run (limits off, seed 2) was discarded and repeated because no node received any frame: the emulated radio had failed. The runner did not detect this.
