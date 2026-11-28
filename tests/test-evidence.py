#!/usr/bin/env python3
"""Check the evidence verifier against changes to a copy of the committed capture."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / "evidence/qnx-8.0.0-reviewed.txt"
MQTT_CAPTURE = ROOT / "evidence/qnx-8.0.0-hardened.txt"
VERIFIED_SUITE = ROOT / "evidence/qnx-8.0.0-clean-checkout.txt"
RECOVERY_CAPTURE = ROOT / "evidence/qnx-8.0.0-mqtt-recovery.txt"
RT_MOMS_CAPTURE = os.environ.get("ROLLOUT_RT_MOMS_CAPTURE")
MQTT_GATE_LINES = (
    'ROLLOUT_MQTT_GATE_upgrade=0:{"event":"decision","workload":"mqtt","direction":"upgrade","verdict":"verified",'
    '"plan":"broker,subscriber","verified":1,"blocked":0,"inconclusive":0,"pruned":0,'
    '"scope":"tested_order","policy":"eligible"}',
    'ROLLOUT_MQTT_GATE_rollback=2:{"event":"decision","workload":"mqtt","direction":"rollback","verdict":"blocked",'
    '"plan":"","verified":0,"blocked":2,"inconclusive":0,"pruned":0}',
)


class EvidenceTests(unittest.TestCase):
    def verify(self, lines, *flags):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "capture.txt"
            path.write_text("\n".join(lines) + "\n")
            return subprocess.run([sys.executable, str(ROOT / "verify-report.py"), str(path), *flags],
                                  capture_output=True, text=True)

    def test_historical_capture_remains_readable(self):
        result = self.verify(CAPTURE.read_text().splitlines(), "--require-reviewed")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_later_failed_terminal_result_is_rejected(self):
        lines = CAPTURE.read_text().splitlines()
        result = self.verify([*lines, "ROLLOUT_QEMU_STATUS=1"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unexpected final status", result.stderr)

    def test_header_cannot_remove_a_manifest_invariant(self):
        lines = []
        for line in CAPTURE.read_text().splitlines():
            if line.startswith("{"):
                entry = json.loads(line)
                if entry.get("workload") == "live":
                    if entry["event"] == "rehearsal":
                        entry["expected"].pop("payload_errors")
                    if entry.get("component") == "handoff":
                        entry["observed"]["payload_errors"] = 1
                line = json.dumps(entry, separators=(",", ":"))
            lines.append(line)
        result = self.verify(lines)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Logged requirements disagree", result.stderr)

    def test_historical_capture_cannot_satisfy_current_provenance_gate(self):
        result = self.verify(CAPTURE.read_text().splitlines(), "--require-provenance")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing build provenance", result.stderr)

    def mqtt_capture_with_receipts(self, receipts=MQTT_GATE_LINES):
        lines = MQTT_CAPTURE.read_text().splitlines()
        end = lines.index("ROLLOUT_PLAN_END=mqtt:2") + 1
        lines[end:end] = receipts
        return lines

    def test_mqtt_gate_accepts_both_receipts(self):
        result = self.verify(self.mqtt_capture_with_receipts(), "--require-mqtt", "--require-provenance")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("native MQTT gate receipts confirm", result.stdout)

    def test_legacy_mqtt_capture_remains_readable(self):
        result = self.verify(MQTT_CAPTURE.read_text().splitlines(), "--require-reviewed", "--require-provenance")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_mqtt_gate_rejects_missing_receipts(self):
        for receipts in ((), MQTT_GATE_LINES[:1], MQTT_GATE_LINES[1:]):
            with self.subTest(receipts=len(receipts)):
                result = self.verify(self.mqtt_capture_with_receipts(receipts), "--require-mqtt", "--require-provenance")
                self.assertEqual(result.returncode, 1)
                self.assertIn("missing an MQTT gate receipt", result.stderr)

    def test_new_capture_requires_receipts_with_default_flags(self):
        lines = self.mqtt_capture_with_receipts(())
        index = next(index for index, line in enumerate(lines) if line.startswith("ROLLOUT_PROVENANCE="))
        provenance = json.loads(lines[index].split("=", 1)[1])
        provenance["schema"] = 3
        lines[index] = "ROLLOUT_PROVENANCE=" + json.dumps(provenance)
        result = self.verify(lines, "--require-reviewed", "--require-provenance")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing an MQTT gate receipt", result.stderr)

    def test_mqtt_gate_rejects_duplicate_or_inconsistent_receipts(self):
        upgrade, rollback = MQTT_GATE_LINES
        cases = (
            ((upgrade, rollback, rollback), "duplicate MQTT gate receipt"),
            ((upgrade, rollback.replace("=2:", "=0:")), "Unexpected MQTT rollback gate decision or exit status"),
            ((upgrade.replace('"eligible"', '"excluded"'), rollback), "Unexpected MQTT upgrade gate decision or exit status"),
        )
        for receipts, message in cases:
            with self.subTest(message=message):
                result = self.verify(self.mqtt_capture_with_receipts(receipts), "--require-mqtt", "--require-provenance")
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_mqtt_gate_rejects_a_capture_missing_the_mqtt_run(self):
        lines = MQTT_CAPTURE.read_text().splitlines()
        begin = lines.index("ROLLOUT_PLAN_BEGIN=mqtt")
        end = lines.index("ROLLOUT_PLAN_END=mqtt:2")
        del lines[begin:end + 1]
        result = self.verify(lines, "--require-reviewed", "--require-provenance")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing the required MQTT rehearsal", result.stderr)

        index = next(index for index, line in enumerate(lines) if line.startswith("ROLLOUT_PROVENANCE="))
        provenance = json.loads(lines[index].split("=", 1)[1])
        del provenance["broker_sha256"]
        lines[index] = "ROLLOUT_PROVENANCE=" + json.dumps(provenance)
        result = self.verify(lines, "--require-mqtt", "--require-provenance")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing the required MQTT rehearsal", result.stderr)

    def test_verified_mqtt_recovery_is_in_the_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            html = Path(temporary) / "report.html"
            result = subprocess.run([sys.executable, str(ROOT / "verify-report.py"), str(VERIFIED_SUITE),
                                     "--mqtt-recovery", str(RECOVERY_CAPTURE), "--html", str(html)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("recovered both retained payloads from the same checkpoint", result.stdout)
            self.assertIn("<caption>Retained payloads recovered after restart</caption>", html.read_text())

    def test_mqtt_recovery_rejects_missing_or_inconsistent_evidence(self):
        original = RECOVERY_CAPTURE.read_text()
        cases = (
            (r"^MQTT_RECOVERY_RETAINED phase=roll-forward [^\n]*topic=rollout-proof/after [^\n]*\n",
             "", "Two independent subscribers did not recover"),
            (r"^(MQTT_RECOVERY_DATABASE phase=after_v2_restart [^\n]*sha256=)[0-9a-f]+",
             r"\g<1>" + "0" * 64, "database identity or contents changed"),
            (r"^MQTT_RECOVERY_BINARY_rollout-proof=[0-9a-f]+",
             "MQTT_RECOVERY_BINARY_rollout-proof=" + "0" * 64, "Unexpected guest hash for rollout-proof"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            capture = Path(temporary) / "changed.txt"
            checksum = RECOVERY_CAPTURE.with_suffix(".adapter.sha256")
            for pattern, replacement, message in cases:
                with self.subTest(message=message):
                    changed, count = re.subn(pattern, replacement, original, flags=re.MULTILINE)
                    self.assertEqual(count, 1)
                    capture.write_text(changed)
                    result = subprocess.run([sys.executable, str(ROOT / "verify-report.py"), str(VERIFIED_SUITE),
                                             "--mqtt-recovery", str(capture), "--mqtt-recovery-adapter", str(checksum)],
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(message, result.stderr)


    @unittest.skipUnless(RT_MOMS_CAPTURE, "Set ROLLOUT_RT_MOMS_CAPTURE to run with a local native capture")
    def test_rt_moms_dry_run_and_mqtt_recovery_are_in_the_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            html = Path(temporary) / "report.html"
            result = subprocess.run([sys.executable, str(ROOT / "verify-report.py"), str(VERIFIED_SUITE),
                                     "--rt-moms", RT_MOMS_CAPTURE, "--mqtt-recovery", str(RECOVERY_CAPTURE),
                                     "--html", str(html)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = html.read_text()
            self.assertIn("RT-MOMS · QNX dry run", report)
            self.assertIn("Both live orders failed at the first replacement", report)
            self.assertIn("The coordinated gate returned exit 0", report)
            self.assertIn("Retained payloads recovered after restart", report)

    @unittest.skipUnless(RT_MOMS_CAPTURE, "Set ROLLOUT_RT_MOMS_CAPTURE to run with a local native capture")
    def test_rt_moms_rejects_missing_or_inconsistent_evidence(self):
        cases = (
            (r"^RTMOMS_CLIENT \S+-step1-s3-c2 [^\n]*\n", "", "Both native RT-MOMS shared-memory rejections"),
            (r"^RTMOMS_CUTOVER [^\n]*\n", "", "RT-MOMS admission and queue receipts disagree"),
            (r"^RTMOMS_GATE coordinated exit=0$", "RTMOMS_GATE coordinated exit=2", "Unexpected RT-MOMS gate decisions"),
            (r"^(RTMOMS_OUTPUT \S+-step3-s3-c3 sorted.bin sha256=)[0-9a-f]+", r"\g<1>" + "0" * 64,
             "RT-MOMS output differs from its reference"),
            (r"^(RTMOMS_SHA256 /system/rt-moms/adapter )[0-9a-f]+", r"\g<1>" + "0" * 64,
             "RT-MOMS guest copy differs from the codelab"),
        )
        original = Path(RT_MOMS_CAPTURE).read_text()
        with tempfile.TemporaryDirectory() as temporary:
            capture = Path(temporary) / "changed.txt"
            for pattern, replacement, message in cases:
                with self.subTest(message=message):
                    changed, count = re.subn(pattern, replacement, original, flags=re.MULTILINE)
                    self.assertEqual(count, 1)
                    capture.write_text(changed)
                    result = subprocess.run([sys.executable, str(ROOT / "verify-report.py"), str(VERIFIED_SUITE),
                                             "--rt-moms", str(capture)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
