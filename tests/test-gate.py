"""Gate control flow and offline checks over the two existing QNX recordings."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import gate
from recovery.contract import digest, encoded
from rollback import EXAMPLES, RECEIPT_SOURCE

POSITIVE = "backup-positive"
FULL = "backup-journal"


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        shutil.copytree(ROOT/"evidence/publisher/receipt", self.path/"export")
        shutil.copytree(ROOT/"evidence/import/receipt", self.path/"trial")
        request = json.loads((self.path/"export/source/request.json").read_bytes())
        self.inputs = request["inputs"]
        self.app = digest((ROOT/"examples/publisher/receipt-app.py").read_bytes())
        self.contract, self.trial = EXAMPLES["receipt"]

    def seal(self, plan):
        # Offline envelope over existing recordings, not evidence of a fresh run.
        record = dict(schema="qnx-gate/1", plan=plan, source=RECEIPT_SOURCE, trial=self.trial,
                      launch=gate.launch_id(self.inputs, self.app, plan),
                      app=self.app, contract=self.contract)
        raw = encoded(record) + b"\n"
        (self.path/"gate.json").write_bytes(raw)
        return digest(raw)

    def check(self, plan, receipt, status):
        result = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), "check-gate",
                                 "--record", str(self.path), "--receipt", receipt,
                                 "--plan", plan, "--json"], capture_output=True)
        self.assertEqual(result.returncode, status, result.stderr or result.stdout)
        row = json.loads(result.stdout)
        self.assertEqual(row["status"], status)
        self.assertFalse(row["deployment"])
        return row

    def test_explicit_hold_despite_good_alternative(self):
        row = self.check(POSITIVE, self.seal(POSITIVE), 2)
        self.assertIsNone(row["qualified"])
        self.assertEqual(row["observations"][POSITIVE]["errors"], {"station/banner": "deleted value returned"})
        self.assertEqual(row["observations"][FULL]["met"], 4)

    def test_requested_plan_qualifies(self):
        self.assertEqual(self.check(FULL, self.seal(FULL), 0)["qualified"], FULL)

    def test_cannot_substitute_another_plan(self):
        self.check(FULL, self.seal(POSITIVE), 3)

    def test_receipt_must_be_saved_separately(self):
        self.seal(FULL)
        self.check(FULL, self.trial, 3)

    def test_cannot_use_edited_manifest(self):
        receipt = self.seal(POSITIVE)
        self.seal(FULL)
        self.check(FULL, receipt, 3)

    def test_missing_source_acknowledgements(self):
        receipt = self.seal(FULL)
        (self.path/"export/source/journal.jsonl").unlink()
        self.check(FULL, receipt, 3)

    def test_incomplete_export(self):
        receipt = self.seal(FULL)
        journal = self.path/"export/journal.jsonl"
        journal.write_bytes(journal.read_bytes().splitlines(keepends=True)[0])
        self.check(FULL, receipt, 3)

    def test_changed_destination_receipt(self):
        receipt = self.seal(FULL)
        (self.path/"trial/serial.jsonl").write_bytes(b"[]\n")
        self.check(FULL, receipt, 3)

    def test_repeat_lock_covers_app_inputs_and_plan(self):
        launch = gate.launch_id(self.inputs, self.app, POSITIVE)
        lock = launch + ":" + self.contract
        gate.approved(lock, 0, launch, "START")
        gate.approved(lock, 1, self.contract, "REHEARSE")
        for wrong in (gate.launch_id(self.inputs, self.app, FULL),
                      gate.launch_id(self.inputs, "0"*64, POSITIVE),
                      gate.launch_id("0"*64, self.app, POSITIVE)):
            with self.assertRaisesRegex(ValueError, "launch differs"):
                gate.approved(lock, 0, wrong, "START")
        with self.assertRaisesRegex(ValueError, "contract differs"):
            gate.approved(lock, 1, "0"*64, "REHEARSE")

    def test_both_approvals_required(self):
        with patch.object(sys.stdin, "isatty", return_value=True):
            for stage, text in enumerate(("START", "REHEARSE")):
                with patch("builtins.input", return_value="yes"), self.assertRaisesRegex(ValueError, "declined"):
                    gate.approved(None, stage, self.contract, text)

    def test_no_automatic_approval(self):
        with patch.object(sys.stdin, "isatty", return_value=False), self.assertRaisesRegex(ValueError, "terminal"):
            gate.approved(None, 0, self.contract, "START")

    def test_no_automatic_plan(self):
        proc = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), "gate", "--plan", "auto"],
                              capture_output=True)
        self.assertEqual(proc.returncode, 3)
        self.assertIn(b"invalid choice", proc.stderr)


if __name__ == "__main__":
    unittest.main()
