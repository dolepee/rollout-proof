"""Check the external source, operator inputs and trial without launching QEMU."""
import base64
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery.contract import digest, encoded, parse
from recovery.imported import contract, imported, prepare
from rollback import EXAMPLES

EX = ROOT / "examples/import"
BASELINE = EX / "packing.baseline.json"
CHANGES = EX / "packing.journal.jsonl"
RECORD = ROOT / "evidence/import/packing"
TARGET = EX / "packing.target.json"


class Imports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.policy = contract((EX / "packing.contract.json").read_bytes(), EXAMPLES["packing"][0])
        self.rows = [parse(line) for line in CHANGES.read_bytes().splitlines()]

    def cli(self, code, *args):
        proc = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *map(str, args), "--json"],
                              cwd=self.tmp, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        result = parse(proc.stdout)
        self.assertEqual(result["status"], code)
        self.assertFalse(result["deployment"])
        if code:
            self.assertIsNone(result["qualified"])
        return result

    def reject_rebound(self, reason):
        stream = b"".join(encoded(row) + b"\n" for row in self.rows)
        amended = dict(self.policy, journal_sha256=digest(stream))
        with self.assertRaisesRegex(ValueError, reason):
            imported(amended, BASELINE.read_bytes(), stream)

    def test_source_readback_and_exported_wire_agree(self):
        # Independent of the recovery decoder. Match the original subscriber
        # readback and real QoS1 bytes from a *different* guest invocation.
        raw = "".join(json.loads((EX/"packing.source.json").read_bytes()))
        self.assertEqual(digest(raw.encode()), "261e77ac2622828fcffba4a0eeb7bb2510a09c5ff142523559ed04de93036cd1")
        raw = raw.replace("\r", "")
        self.assertIn("RESTORE_COMPARE_TARGET=QNX 8.0.0 x86pc", raw)
        blocks = re.split(r"^mosquitto version (1\.5\.[56])\n", raw, flags=re.M)
        self.assertEqual(blocks[1::2], ["1.5.5","1.5.5","1.5.6","1.5.6"])
        actual = []
        for block in blocks[2::2]:
            pairs = re.findall(r"echo ([A-Za-z0-9+/=]+)\|base64[^\n]+\nREPLY_RC=28\n([A-Za-z0-9+/=]+)\n", block)
            events = []
            for tx, rx in pairs:
                tx, rx = base64.b64decode(tx, validate=True), base64.b64decode(rx, validate=True)
                self.assertEqual(tx[:2], b"\x10\x16")
                self.assertEqual(rx[:4], b"\x20\x02\0\0")
                events.append((tx[24:], rx[4:]))
            actual.append(events)
        self.assertEqual(list(map(len, actual)), [3, 3, 3, 4])
        baseline = {}
        for request, response in actual[1]:
            self.assertEqual(request[0], 0x82)
            self.assertEqual(response[:6], b"\x90\x03\0\1\0\x31")
            size = int.from_bytes(response[7:9], "big")
            topic = response[9:9+size]
            self.assertEqual(request[6:-1], topic)
            baseline[topic.decode()] = response[9+size:].decode()
        self.assertEqual(baseline, parse(BASELINE.read_bytes())["values"])
        self.assertEqual([(tx.hex(), rx.hex()) for tx, rx in actual[2]],
                         [(row["publish_hex"], row["puback_hex"]) for row in self.rows])
        self.assertEqual(BASELINE.read_bytes(), (RECORD/"baseline.json").read_bytes())
        self.assertEqual(CHANGES.read_bytes(), (RECORD/"journal.jsonl").read_bytes())

    def test_acceptance_control(self):
        result = self.cli(0, "example", "packing")
        self.assertEqual(result["qualified"], "backup-journal")
        self.assertEqual([result["observations"][n]["met"] for n in
                         ("backup", "empty-changes", "backup-positive", "backup-journal")], [2, 2, 3, 4])
        self.assertEqual(result["input_kind"], "imported")
        self.cli(2, "example", "packing", "--plan", "backup-positive")

    def test_changed_requirement_no_eligible_plan(self):
        other = ROOT / "evidence/import/packing-hold"
        for name in ("baseline.json","journal.jsonl"):
            self.assertEqual((RECORD/name).read_bytes(), (other/name).read_bytes())
        result = self.cli(2, "example", "packing-hold")
        self.assertEqual(result["observations"]["backup-journal"]["errors"], {"pack/style": "wrong value"})
        self.assertTrue(all(row["errors"] for row in result["observations"].values()))

    def test_prepare_is_reproducible_and_not_an_approval(self):
        for name in ("packing", "packing-hold"):
            out = self.tmp / (name + ".json")
            prepare(EX / (name+".requirements.json"), TARGET, BASELINE, CHANGES, out)
            self.assertEqual(digest(out.read_bytes()), EXAMPLES[name][0])
            self.assertEqual(out.read_bytes(), (EX/(name+".contract.json")).read_bytes())
            self.cli(0 if name == "packing" else 2, "verify", "--contract", out, "--pin", EXAMPLES[name][0],
                     "--receipt", EXAMPLES[name][1], "--record", ROOT/"evidence/import"/name)

    def test_missing_before_guest_access(self):
        bad = self.tmp/"missing.jsonl"
        bad.write_bytes(encoded(self.rows[0]) + b"\n" + encoded(self.rows[-1]) + b"\n")
        out = self.tmp/"not-created"
        result = self.cli(3, "rehearse", "--contract", EX/"packing.contract.json", "--pin", EXAMPLES["packing"][0],
                          "--guest", self.tmp/"not-a-guest", "--baseline", BASELINE, "--journal", bad, "--out", out)
        self.assertIn("journal differs", result["error"])
        self.assertFalse(out.exists())

    def test_mismatched_packet_acknowledgement(self):
        self.rows[0]["puback_hex"] = self.rows[-1]["puback_hex"]
        self.reject_rebound("PUBACK")

    def test_missing_journal_entry(self):
        del self.rows[1]
        self.reject_rebound("missing or extra")

    def test_duplicate_sequence(self):
        self.rows[2]["seq"] -= 1
        self.reject_rebound("out-of-order")

    def test_wrong_release(self):
        self.rows[2]["release"] = "previous"
        self.reject_rebound("wrong publisher")

    def test_bad_tombstone(self):
        self.rows[1]["op"] = "put"
        self.reject_rebound("explicit deletion")

    def test_wrong_baseline_after_rebinding(self):
        data = parse(BASELINE.read_bytes())
        data["base"] -= 1
        raw = encoded(data)
        with self.assertRaisesRegex(ValueError, "another gateway"):
            imported(dict(self.policy, baseline_sha256=digest(raw)), raw, CHANGES.read_bytes())

    def test_wrong_guest_denied_before_boot(self):
        fake = self.tmp / "not-a-guest"
        fake.mkdir()
        (fake / "ifs.bin").write_bytes(b"not the approved image")
        output = self.tmp / "should-not-exist"
        error = self.cli(3, "rehearse", "--contract", EX/"packing.contract.json", "--pin", EXAMPLES["packing"][0],
                         "--guest", fake, "--baseline", BASELINE, "--journal", CHANGES, "--out", output)
        self.assertIn("wrong approved guest", error["error"])
        self.assertFalse(output.exists())

    def test_ambiguous_packet_identifier(self):
        last = self.rows[-1]
        last["publish_hex"] = last["publish_hex"].replace("012f", "012d")
        last["puback_hex"] = self.rows[0]["puback_hex"]
        self.reject_rebound("duplicate packet")

    def test_version_disagreement(self):
        different = dict(self.policy, destination="0.1.2")
        raw = encoded(different)
        with self.assertRaisesRegex(ValueError, "wrong destination"):
            contract(raw, digest(raw))

    def test_wrong_receipt(self):
        self.cli(3, "verify", "--contract", EX/"packing.contract.json", "--pin", EXAMPLES["packing"][0],
                 "--record", RECORD, "--receipt", EXAMPLES["packing-hold"][1])

    def test_no_source_replay_inside_imported_workload(self):
        transcript = [parse(line) for line in (RECORD/"serial.jsonl").read_bytes().splitlines()]
        self.assertIn("RESTORE_COMPARE_STATUS=0", transcript[0])
        actual = "".join(transcript[1:])
        self.assertNotIn("mosquitto-v2", actual)
        self.assertNotIn("mosquitto version 1.5.6", actual)
        self.assertEqual(actual.count("mosquitto version 1.5.5"), 9)
        self.assertIn("dgst -sha256 $bin/mosquitto-v1", actual)


if __name__ == "__main__":
    unittest.main()
