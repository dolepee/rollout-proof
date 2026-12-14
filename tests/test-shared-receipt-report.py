"""Regression tests for the requested shared-topic plan's human-readable evidence."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import shared

EVIDENCE = ROOT/"evidence/shared"
SOURCE = "f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436"
RUN = "af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb"
RESULT = "09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12"
PLAN = "session-latest"


class RequestedSharedReport(unittest.TestCase):
    def test_pinned_archive_states_observed_counts_and_exact_first_difference(self):
        command = [sys.executable, "-BS", str(ROOT/"rollback.py"), "check-shared",
                   "--record", str(EVIDENCE/"source"), "--receipt", SOURCE,
                   "--trial", str(EVIDENCE/"trial"), "--run", RUN, "--result", RESULT,
                   "--plan", PLAN]
        text = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(text.returncode, 2, text.stdout + text.stderr)
        self.assertEqual(text.stdout.count("Retained requirements met: 4/4"), 1)
        self.assertEqual(text.stdout.count("Audit deliveries observed: 1/2 expected"), 1)
        self.assertIn('First audit difference at entry #1: expected "head-B", observed "head-C"', text.stdout)
        self.assertIn("application saves not checked", text.stdout)
        self.assertIn("requested plan remains blocked", text.stdout)

        machine = subprocess.run([*command, "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(machine.returncode, 2, machine.stdout + machine.stderr)
        report = json.loads(machine.stdout)
        self.assertEqual(report["requested"], PLAN)
        self.assertEqual(report["observations"][PLAN]["audit"], ["head-C"])
        self.assertIsNone(report["qualified"])
        self.assertEqual(set(report["observations"][PLAN]),
                         {"retained", "station", "audit", "station_resumed", "audit_resumed",
                          "errors", "checkpoint_sha256", "restarted_pid"})
        self.assertNotIn("Audit deliveries observed", machine.stdout)

        command[command.index("--result")+1] = "0"*64
        stopped = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(stopped.returncode, 3, stopped.stdout + stopped.stderr)
        self.assertNotIn("Retained requirements met", stopped.stdout)
        self.assertNotIn("Audit deliveries observed", stopped.stdout)

    def render(self, expected, observed, *, retained=None, backlog=False, prefix=()):
        requirements = {"route": "C", "retired-banner": None}
        station, audit = {"client_id": "Station", "current": "C"}, {"client_id": "Audit", "history": expected}
        source = SimpleNamespace(desired={"required": requirements, "journal_sha256": "journal"},
                                 contract="contract", topic="route", checkpoint={} if backlog else None,
                                 backlog=backlog, expected_audit=list(prefix)+expected)
        task = dict(plan=PLAN, source="source", station=station, audit=audit,
                    audit_prefix={"sha256": "prefix"} if backlog else None)
        row = shared.observed_row(station, audit, source, requirements if retained is None else retained,
                                  ["C"], observed, True, True)
        args = SimpleNamespace(run="run", result="result", json=False)
        facts = dict(backup_sha256="backup", initial_queues={"station": [], "audit": list(prefix)},
                     observations={PLAN: row})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = shared.report(args, task, source, facts)
        return status, out.getvalue()

    def test_complete_and_first_positional_missing_changed_or_extra(self):
        for observed, status_code, explanation in (
            (["B", "C"], 0, "Audit history matches the expected order."),
            (["B"], 2, 'First audit difference at entry #2: missing expected "C"'),
            ([], 2, 'First audit difference at entry #1: missing expected "B"'),
            (["C", "B"], 2, 'First audit difference at entry #1: expected "B", observed "C"'),
            (["B", "C", "C"], 2, 'First audit difference at entry #3: unexpected extra "C"'),
        ):
            with self.subTest(observed=observed):
                status, output = self.render(["B", "C"], observed)
                self.assertEqual(status, status_code)
                self.assertIn(f"Audit deliveries observed: {len(observed)}/2 expected", output)
                self.assertIn(explanation, output)

    def test_repeats_report_position_not_distinct_publish_identity(self):
        status, text = self.render(["C", "C"], ["C"])
        self.assertEqual(status, 2)
        self.assertIn('entry #2: missing expected "C"', text)
        self.assertNotIn("publish", text)
        self.assertEqual(self.render(["C", "C"], ["C", "C"])[0], 0)

    def test_retained_absence_requires_a_witness_and_backlog_counts_approved_prefix(self):
        status, text = self.render(["B", "C"], ["prior", "B"], backlog=True, prefix=["prior"],
                                   retained={"route": "C"})
        self.assertEqual(status, 2)
        self.assertIn("Retained requirements met: 1/2", text)
        self.assertIn("Audit deliveries observed: 2/3 expected", text)
        self.assertIn('entry #3: missing expected "C"', text)


if __name__ == "__main__":
    unittest.main()
