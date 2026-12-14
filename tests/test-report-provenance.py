"""Guest timing on the public report interface. Never start a guest in this suite."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rollback

RETURN_PIN = "08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec"
RETURNING = ["check-gate", "--record", "evidence/return/receipt", "--plan", "session-journal",
             "--receipt", RETURN_PIN]


class ReportProvenance(unittest.TestCase):
    def run_command(self, *args):
        return subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=15)

    def expect_timing(self, obj, fresh):
        self.assertEqual(obj["guest_exchange_seconds"], 2)
        self.assertEqual(obj.pop("guest_timing"),
                         dict(schema="qnx-guest-timing/1",
                              source="current-guest-run" if fresh else "recorded-guest-run",
                              guest_started_this_invocation=fresh, scope="retained-absence-probe",
                              configured_window_seconds=2))

    def test_recorded_import_fixture_and_returning_receipt(self):
        contract, receipt = rollback.EXAMPLES["packing"]
        cases = (
            (["example", "packing", "--plan", "backup-positive"], 2, "imported"),
            (["example", "line"], 0, "fixture"),
            (RETURNING, 2, "imported"),
            (["verify", "--contract", "examples/import/packing.contract.json", "--pin", contract,
              "--record", "evidence/import/packing", "--receipt", receipt], 0, "imported"),
        )
        for args, status, kind in cases:
            with self.subTest(args=args):
                legacy = self.run_command(*args, "--json")
                opt = self.run_command(*args, "--timing-json")
                self.assertEqual((legacy.returncode, opt.returncode), (status, status),
                                 (legacy.stdout, legacy.stderr, opt.stdout, opt.stderr))
                self.assertEqual((legacy.stderr, opt.stderr), ("", ""))
                data = json.loads(opt.stdout)
                self.assertEqual(data["input_kind"], kind)
                self.expect_timing(data, False)
                self.assertEqual(legacy.stdout, json.dumps(data, sort_keys=True) + "\n")

    def test_mock_current_capture_reports_this_invocation_not_source_timing(self):
        contract_pin, saved_receipt = rollback.EXAMPLES["packing"]
        from_fixture = ROOT/"examples/import/packing"
        args = ["rehearse", "--contract", str(from_fixture.with_suffix(".contract.json")),
                "--pin", contract_pin, "--baseline", str(from_fixture.with_suffix(".baseline.json")),
                "--journal", str(from_fixture.with_suffix(".journal.jsonl")), "--guest", "mock-only",
                "--out", "unused", "--plan", "backup-journal"]
        observed = {"backup-journal": {"errors": {}, "met": 4, "total": 4}}
        out = io.StringIO()
        with patch.object(rollback.imported, "capture",
                          return_value=(observed, "backup-journal", saved_receipt)) as mock_capture, redirect_stdout(out):
            self.assertEqual(rollback.main([*args, "--timing-json"]), 0)
        mock_capture.assert_called_once()
        data = json.loads(out.getvalue())
        self.assertEqual(data["input_kind"], "imported")
        self.expect_timing(data, True)
        self.assertFalse(data["deployment"])

    def test_missing_evidence_does_not_claim_timing(self):
        args = RETURNING[:-1] + ["0"*64]
        before, after = (self.run_command(*args, flag) for flag in ("--json", "--timing-json"))
        self.assertEqual((before.returncode, after.returncode), (3, 3))
        self.assertEqual((before.stdout, before.stderr), (after.stdout, after.stderr))
        data = json.loads(after.stdout)
        self.assertIsNone(data["qualified"])
        self.assertNotIn("guest_timing", data)

    def test_publisher_timeout_parses_only_for_the_launched_gate(self):
        gate_args = ["gate", "--plan", "backup-positive", "--app", "not-executed",
                     "--publisher", "no-profile", "--requirements", "no-policy", "--out", "no-output"]
        failure = ValueError("controlled stop before publisher launch")
        with patch.object(rollback.gate, "run", side_effect=failure) as run, redirect_stderr(io.StringIO()):
            self.assertEqual(rollback.main(gate_args), 3)
            self.assertIsNone(run.call_args.args[0].publisher_timeout_seconds)
            for value in (1, 30):
                self.assertEqual(rollback.main([*gate_args, "--publisher-timeout-seconds", str(value)]), 3)
                self.assertEqual(run.call_args.args[0].publisher_timeout_seconds, value)
            self.assertEqual(run.call_count, 3)

        for bad in ("auto", "0", "31", "private-test-argument"):
            refused = self.run_command(*gate_args, "--publisher-timeout-seconds", bad)
            self.assertEqual(refused.returncode, 3)
            self.assertIn("--publisher-timeout-seconds needs a whole number from 1 to 30", refused.stderr)
            self.assertNotIn("private-test-argument", refused.stderr)
        for args in (RETURNING, ["observe"]):
            refused = self.run_command(*args, "--publisher-timeout-seconds", "5")
            self.assertEqual(refused.returncode, 3)
            self.assertIn("invalid invocation", refused.stderr)

    def test_output_modes_are_exclusive_and_legacy_abbreviation_still_works(self):
        args = ["example", "packing"]
        original, abbreviated = (self.run_command(*args, flag) for flag in ("--json", "--j"))
        self.assertEqual((original.returncode, original.stdout, original.stderr),
                         (abbreviated.returncode, abbreviated.stdout, abbreviated.stderr))
        bad = self.run_command(*args, "--json", "--timing-json")
        self.assertEqual(bad.returncode, 3)
        self.assertEqual(bad.stderr, "")
        self.assertNotIn("guest_timing", json.loads(bad.stdout))


if __name__ == "__main__":
    unittest.main()
