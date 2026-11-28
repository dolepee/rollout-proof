#!/usr/bin/env python3
"""Check the evidence verifier against changes to a copy of the committed capture."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / "evidence/qnx-8.0.0-reviewed.txt"
MQTT_CAPTURE = ROOT / "evidence/qnx-8.0.0-hardened.txt"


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

    def test_mqtt_gate_accepts_complete_mqtt_capture(self):
        result = self.verify(MQTT_CAPTURE.read_text().splitlines(), "--require-mqtt", "--require-provenance")
        self.assertEqual(result.returncode, 0, result.stderr)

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


if __name__ == "__main__":
    unittest.main()
