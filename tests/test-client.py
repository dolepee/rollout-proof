"""Offline checks of an observed Eclipse Paho session and separate recovery guest."""
import base64
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import publisher
from recovery.contract import parse, encoded
from rollback import EXAMPLES, RECEIPT_SOURCE

ACTIVE = ROOT / "evidence/publisher/receipt"
TRIAL = ROOT / "evidence/import/receipt"
EX = ROOT / "examples/publisher"


class Client(unittest.TestCase):
    def setUp(self):
        self.files = publisher.source_files(ACTIVE)
        self.stream = [parse(line) for line in self.files["journal.jsonl"].splitlines()]

    def replay_changed(self, reason):
        self.files["journal.jsonl"] = b"".join(encoded(item)+b"\n" for item in self.stream)
        with self.assertRaisesRegex(ValueError, reason):
            publisher.readback(self.files, ACTIVE/"source")

    def test_external_client_not_a_plan(self):
        publisher.verify(ACTIVE, RECEIPT_SOURCE, quiet=True)
        app = parse(self.files["writer.json"])
        self.assertNotIn("changes", app)
        self.assertEqual(app["client_id"], "deskApp")
        self.assertEqual(app["source"]["version"], "2.1.4")
        self.assertEqual(parse(self.files["target.json"])["version"], "2.0.23")
        for a, b in (("writer.json","publisher"), ("requirements.json","requirements"), ("target.json","target")):
            self.assertEqual(self.files[a], (EX/("receipt."+b+".json")).read_bytes())
        for name in ("baseline.json","journal.jsonl"):
            self.assertEqual((ACTIVE/name).read_bytes(), (TRIAL/name).read_bytes())
        self.assertEqual(len(self.stream), 6)
        self.assertEqual(self.stream[0]["reply"], "20020000")
        self.assertEqual(self.stream[-1]["sent"], "e000")
        exported = [parse(line) for line in (TRIAL/"journal.jsonl").read_bytes().splitlines()]
        self.assertEqual([row["op"] for row in exported], ["put", "put", "delete", "put"])
        for idx, (evt, wire) in enumerate(zip(exported, self.stream[1:5]), 1):
            self.assertEqual(evt["publish_hex"], wire["sent"])
            self.assertEqual(evt["puback_hex"], wire["reply"])
            self.assertEqual(wire["reply"], "400200%02x" % idx)
        self.assertNotIn(b"mosquitto-v2", (TRIAL/"serial.jsonl").read_bytes())

    def test_requested_bad_plan_and_good_alternative(self):
        for plan, code in (("backup-positive",2), ("auto",0)):
            done = subprocess.run([sys.executable,"-BS",str(ROOT/"rollback.py"),"example","receipt",
                                   "--json","--plan",plan],capture_output=True)
            self.assertEqual(done.returncode, code, done.stdout)
            data = json.loads(done.stdout)
            self.assertEqual(data["receipt"], EXAMPLES["receipt"][1])
            self.assertEqual(data["observations"]["backup-positive"]["errors"],
                             {"station/banner":"deleted value returned"})
            self.assertEqual(data["qualified"], None if code else "backup-journal")
            self.assertFalse(data["deployment"])

    def test_missing_real_guest_puback(self):
        original = base64.b64encode(bytes.fromhex("2002000040020003"))
        transcript = self.files["serial.jsonl"]
        self.assertGreaterEqual(transcript.count(original), 1)
        # Change only the broker session for the client's third message,
        # leaving the client's purported acknowledgement intact.
        at = transcript.rfind(original)
        self.files["serial.jsonl"] = transcript[:at] + base64.b64encode(bytes.fromhex(
            "20020000")) + transcript[at+len(original):]
        self.replay_changed("missing actual broker PUBACK")

    def test_disagreeing_client_and_broker(self):
        self.stream[2]["reply"] = "40020004"
        self.replay_changed("actual QNX reply differ")

    def test_short_publisher(self):
        self.stream.pop(-2)
        self.replay_changed("approved final revision")

    def test_missing_disconnect(self):
        self.stream.pop()
        self.replay_changed("missing client frame")

    def test_excess_changes_after_watermark(self):
        self.stream.insert(-1, self.stream[1])
        self.replay_changed("clean MQTT DISCONNECT")

    def test_nonretained_client_message_stops(self):
        self.stream[1]["sent"] = "32"+self.stream[1]["sent"][2:]
        self.replay_changed("packet type or flags")

    def test_repeated_packet_id(self):
        raw = bytearray.fromhex(self.stream[1]["sent"])
        at = 4 + int.from_bytes(raw[2:4],"big")
        raw[at+1] = 2
        self.stream[1]["sent"] = raw.hex()
        self.replay_changed("consecutive packet IDs")


if __name__ == "__main__":
    unittest.main()
