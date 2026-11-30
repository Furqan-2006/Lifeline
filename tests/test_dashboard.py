import json
import re
import tempfile
import unittest
from pathlib import Path

from dashboard.build import main
from lifeline.__main__ import identity_for


class DashboardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.run = self.root / "run"
        self.run.mkdir()
        self.output = self.root / "replay.html"
        seed = 7
        names = ["n07", "n02", "n10"]
        sender, relay, recipient = [identity_for(seed, name).node_id.hex() for name in names]
        self.scenario = "synthetic </script>"
        self.write_json("manifest.json", {
            "scenario": self.scenario, "seed": seed, "variant": "relay", "area_m": [100, 200],
            "duration_s": 10, "t0_monotonic": 1000, "plan_params": {"droppers": ["n02"], "flooder": "n10"},
        })
        self.write_json("plan.json", {
            "area": [100, 200],
            "nodes": [{"name": name, "node_class": int(index == 1), "range_m": 100,
                       "waypoints": [[0, 10 + index, 20]]} for index, name in enumerate(names)],
        })
        self.write_jsonl("positions.jsonl", [
            {"t": 1, "node": "n07", "x": 30, "y": 40},
            {"t": 0, "node": "n07", "x": 20, "y": 40},
            {"t": 0, "node": "n02", "x": 15, "y": 20},
        ])

        def record(t, event, **fields):
            return {"t": 1000 + t, "event": event, **fields}

        text = {"mid": "aabb", "type": "TEXT", "sender": sender, "size": 125}
        sos = {"mid": "ccdd", "type": "SOS", "sender": recipient, "size": 120}
        logs = {
            "n07": [
                record(-2, "NEIGHBOR_UP", peer=relay),
                record(-1, "TX", mid="hello-only", type="HELLO", sender=sender, ttl=1, size=70),
                record(0.5, "TEXT_SEND", mid="aabb", recipient=recipient, size=10),
                record(0.6, "TX", **text, ttl=12),
                record(8.2, "RX", mid="abee", type="ACK", sender=recipient, ttl=11, size=72, tx="10.0.0.2"),
                record(8.25, "ACK_RX", mid="aabb"),
                record(8.25, "TEXT_END", mid="aabb", outcome="delivered"),
                record(9.0, "NEIGHBOR_DOWN", peer=relay),
            ],
            "n02": [
                record(0.75, "RX", **text, ttl=12, tx="10.0.0.1"),
                record(0.8, "BUF_PUT", mid="aabb", type="TEXT", buffer_size=1),
                record(2.1, "DROP", reason="DUPLICATE", mid="aabb"),
                record(2.2, "DROP", reason="DUPLICATE", mid="aabb"),
                record(7.0, "TX", **text, ttl=11),
                record(8.0, "BUF_EVICT", mid="aabb", type="TEXT", buffer_size=0),
                record(9.7, "RX", **sos, ttl=12, tx="10.0.0.3"),
                record(9.7, "DELIVER", mid="ccdd", type="SOS", sender=recipient),
            ],
            "n10": [
                record(7.25, "RX", **text, ttl=11, tx="10.0.0.2"),
                record(7.26, "DELIVER", mid="aabb", type="TEXT", sender=sender),
                record(9.55, "TX", **sos, ttl=12),
                record(9.6, "SOS_STATE", mid="ccdd", status="active"),
                record(10.5, "DROP", reason="MALFORMED"),
            ],
        }
        for node, rows in logs.items():
            self.write_jsonl(f"{node}.jsonl", [{"node": node, **row} for row in rows])
        self.assertEqual(main([str(self.run), "-o", str(self.output)]), 0)
        self.html = self.output.read_text(encoding="utf-8")
        data_script = re.search(r'<script id="run-data" type="application/json">(.*?)</script>', self.html)
        self.data = json.loads(data_script.group(1))

    def write_json(self, filename, data):
        (self.run / filename).write_text(json.dumps(data), encoding="utf-8")

    def write_jsonl(self, filename, rows):
        (self.run / filename).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_clock_alignment_and_neighbor_ids(self):
        self.assertEqual(self.data["start"], -2)
        self.assertEqual(self.data["end"], 10.5)
        self.assertEqual(self.data["links"], [[-2, "n07", "n02", True], [9, "n07", "n02", False]])
        self.assertEqual(self.data["nodes"][0]["positions"], [[0, 20, 40], [1, 30, 40]])
        self.assertEqual(self.data["nodes"][2]["positions"], [[0, 12, 20]])
        self.assertEqual([node["role"] for node in self.data["nodes"]], [None, "Dropper", "Flooder"])

    def test_message_paths_and_end_to_end_ack(self):
        text, sos = self.data["messages"]
        self.assertEqual((text["sender"], text["recipient"]), ("n07", "n10"))
        self.assertEqual(text["hops"], [[0.75, "n07", "n02"], [7.25, "n02", "n10"]])
        self.assertEqual(text["sent"], 0.5)
        self.assertEqual(text["deliveries"], [[7.26, "n10"]])
        self.assertEqual(text["ack"], 8.25)
        self.assertEqual(text["carries"], [[0.8, 7.0, "n02"]])
        self.assertEqual((sos["sender"], sos["sent"], sos["status"]), ("n10", 9.55, "active"))
        self.assertEqual(sos["hops"], [[9.7, "n10", "n02"]])
        self.assertEqual(sos["deliveries"], [[9.7, "n02"]])

    def test_compact_standalone_output(self):
        self.assertEqual(self.data["scenario"], self.scenario)
        self.assertNotIn(self.scenario, self.html)
        self.assertNotIn("hello-only", self.html)
        self.assertNotIn("abee", self.html)
        self.assertNotIn("<script src=", self.html)
        self.assertEqual(self.data["drop_counts"], {"DUPLICATE": 2, "MALFORMED": 1})
        self.assertEqual(self.data["drops"], [[2.1, "n02", "DUPLICATE", 2], [10.5, "n10", "MALFORMED", 1]])
