"""Check native shared-topic evidence through the public CLI without a lab."""
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import guest, shared
from recovery.contract import digest, parse

EVIDENCE = ROOT/"evidence/shared"
EXAMPLE = ROOT/"examples/shared"
SOURCE = "f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436"
RUN = "af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb"
RESULT = "09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12"


def cli(*args):
    return subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *map(str, args), "--json"],
                          capture_output=True, text=True)


class Shared(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(trial=EVIDENCE/"trial", run=RUN, result=RESULT,
                                    record=EVIDENCE/"source", receipt=SOURCE, plan="session-latest", json=True)
        self.task, self.source = shared.request(self.args, closed=True)
        self.result = parse((self.args.trial/"result.json").read_bytes())

    def check(self, status=2, *, source=SOURCE, run=RUN, result=RESULT, plan="session-latest", trial=None):
        child = cli("check-shared", "--record", self.args.record, "--receipt", source,
                    "--trial", trial or self.args.trial, "--run", run, "--result", result, "--plan", plan)
        self.assertEqual(child.returncode, status, (child.stdout, child.stderr))
        response = json.loads(child.stdout)
        self.assertEqual(response["status"], status)
        self.assertIsNone(response["qualified"])
        self.assertFalse(response["deployment"])
        return response

    def test_native_same_backup_current_and_history(self):
        report = self.check()
        self.assertEqual(report["initial_queues"], {"station": [], "audit": []})
        self.assertEqual(report["requested"], "session-latest")
        self.assertEqual(report["qualified_alternatives"], [shared.REPLACEMENT])
        self.assertEqual(report["not_tested"], [])
        full, compact, snapshot = (report["observations"][name] for name in shared.PLANS)
        self.assertEqual(full["retained"], compact["retained"])
        self.assertEqual(full["retained"], snapshot["retained"])
        self.assertEqual(full["checkpoint_sha256"], snapshot["checkpoint_sha256"])
        self.assertNotEqual(full["checkpoint_sha256"], compact["checkpoint_sha256"])
        self.assertEqual(full["station"], ["head-B", "head-C"])
        self.assertEqual(full["errors"], {"station": "wrong first setting"})
        self.assertEqual(compact["station"], ["head-C"])
        self.assertEqual(compact["audit"], ["head-C"])
        self.assertEqual(list(compact["errors"]), ["audit"])
        self.assertFalse(snapshot["station_resumed"])
        self.assertTrue(snapshot["audit_resumed"])
        self.assertEqual(snapshot["station"], ["head-C"])
        self.assertEqual(snapshot["audit"], full["audit"])
        self.assertEqual(snapshot["old_station_pending"], full["station"])
        self.assertFalse(snapshot["errors"])

    def test_independent_pins_and_exact_plan(self):
        self.check(status=3, plan=shared.REPLACEMENT)
        self.check(status=3, run="0"*64)
        self.check(status=3, source="0"*64)
        self.check(status=3, result="0"*64)

    def test_prepare_only_and_no_unauthorized_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"trial"
            station = Path(tmp)/"station"
            raw = copy.deepcopy(self.task["station"])
            raw.update(reconnect="resume-required", replacement_id=None, old_stays_offline=False)
            station.write_bytes(shared.canonical(raw))
            def prepare(plan):
                return cli("shared-plan", "--record", self.args.record, "--receipt", SOURCE,
                           "--station", station, "--audit", EXAMPLE/"audit.json", "--plan", plan,
                           "--out", out)
            stopped = prepare(shared.REPLACEMENT)
            self.assertEqual(stopped.returncode, 3)
            self.assertIn("not authorized", stopped.stdout)
            self.assertFalse(out.exists())
            ok = prepare("session-journal")
            self.assertEqual(ok.returncode, 0, ok.stdout)
            approval = json.loads(ok.stdout)
            self.assertEqual(set(f.name for f in out.iterdir()), {"request.json"})
            self.assertEqual(approval["request"]["station"], raw)

    def test_policies_cannot_be_inferred_or_aliased(self):
        for slot, changes in (
            ("station", {"old_stays_offline": False}),
            ("station", {"old_stays_offline": "true"}),
            ("station", {"replacement_id": "RouteLog"}),
            ("station", {"replacement_id": "deskApp"}),
            ("station", {"client_id": "a123456789"}),
            ("station", {"reconnect": "resume-required"}),
            ("station", {"current": "head-D"}),
            ("station", {"topic": "station/other"}),
            ("station", {"base": float(self.task["station"]["base"])}),
            ("audit", {"history": ["head-C"]}),
            ("audit", {"history": ["head-C", "head-B"]}),
            ("audit", {"history": ["head-B", "head-C", "head-C"]}),
            ("audit", {"client_id": self.task["station"]["client_id"]}),
            ("audit", {"release": "another-release"}),
            ("audit", {"command": "not supported"}),
        ):
            with self.subTest(slot=slot, changes=changes):
                task = copy.deepcopy(self.task)
                task[slot].update(changes)
                with self.assertRaises(ValueError):
                    shared.inputs(task, self.args.record)

    def test_missing_or_stale_evidence_stops_even_when_given_a_new_result_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"request.json").write_bytes((self.args.trial/"request.json").read_bytes())
            for key, records in (
                ("missing", self.result["serial"][:-1]),
                ("trailing", self.result["serial"]+[self.result["serial"][0]]),
                ("unordered", self.result["serial"][:-2]+self.result["serial"][-2:][::-1]),
            ):
                with self.subTest(key=key):
                    raw = shared.canonical(dict(self.result, serial=records))
                    (path/"result.json").write_bytes(raw)
                    self.check(status=3, trial=path, result=digest(raw))
            raw = shared.canonical(dict(self.result, run="0"*64))
            (path/"result.json").write_bytes(raw)
            self.check(status=3, trial=path, result=digest(raw))
            (path/"result.json").write_bytes((self.args.trial/"result.json").read_bytes())
            (path/"extra").write_text("unused")
            self.check(status=3, trial=path)

    def test_mixed_serial_cannot_replay_under_a_fresh_approval(self):
        task = dict(self.task, nonce="0"*64)
        fresh = digest(shared.canonical(task))
        with self.assertRaises(ValueError):
            shared.matrix(guest.Capture(self.result["serial"]), task, fresh, self.source)

    def test_offline_never_launches_qemu(self):
        with mock.patch.object(shared.guest, "boot_guest", side_effect=AssertionError), \
                mock.patch.object(shared.guest, "check_host", side_effect=AssertionError), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(shared.verify(self.args), 2)
        self.assertEqual(json.loads(out.getvalue())["qualified_alternatives"], [shared.REPLACEMENT])

    def test_text_distinguishes_capture_and_replay_but_json_is_unchanged(self):
        for json_mode in (False, True):
            texts = []
            for fresh in (True, False):
                args = SimpleNamespace(**vars(self.args))
                args.json = json_mode
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(shared.verify(args, fresh_capture=fresh), 2)
                texts.append(out.getvalue())
            if json_mode:
                self.assertEqual(*texts)
            else:
                self.assertIn("NATIVE QNX SHARED TOPIC REHEARSAL", texts[0])
                self.assertIn("RECORDED QNX SHARED TOPIC REHEARSAL", texts[1])
                self.assertEqual(texts[0].splitlines()[1:], texts[1].splitlines()[1:])

    def test_stale_middle_fails_even_if_first_and_last_match(self):
        row = shared.observed_row(self.task["station"], {"history": ["head-C", "head-D", "head-C"]},
                                  self.source, self.source.desired["required"], ["head-C", "head-D", "head-C"],
                                  ["head-C", "head-D", "head-C"], True, True)
        self.assertEqual(row["errors"], {"station": "unexpected later setting"})

    def test_one_current_value_can_satisfy_both_and_preserve_resumption(self):
        row = shared.observed_row(self.task["station"], {"history": ["head-C"]}, self.source,
                                  self.source.desired["required"], ["head-C"], ["head-C"], True, True)
        self.assertEqual(row["errors"], {})
        self.assertTrue(row["station_resumed"])

    def test_absent_retained_or_repeat_loss_does_not_count_as_complete_history(self):
        retained = dict(self.source.desired["required"], **{self.source.topic: None})
        row = shared.observed_row(self.task["station"], {"history": ["head-C", "head-C"]}, self.source,
                                  retained, ["head-C"], ["head-C"], True, True)
        self.assertEqual(set(row["errors"]), {"retained", "audit"})
        with self.assertRaises(ValueError):
            shared.observed_row(self.task["station"], self.task["audit"], self.source,
                                retained, ["head-C"], [], True, False)

    def test_core_client_retry_does_not_inflate_history(self):
        # Confirm retained plus logical deliveries, not duplicate PUBLISH flags.
        row = shared.matrix(guest.Capture(self.result["serial"]), self.task, RUN, self.source)
        self.assertEqual(row["observations"]["session-journal"]["audit"], ["head-B", "head-C"])


if __name__ == "__main__":
    unittest.main()
