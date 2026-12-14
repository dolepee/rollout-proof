"""Public CLI diagnostics, mocked native serial, and a disposable local app."""
import contextlib
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rollback
from recovery import diagnostics, guest, shared

ARCHIVE = ROOT/"evidence/shared"
SOURCE = "f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436"
RUN = "af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb"
RESULT = "09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12"
RETURNING = ROOT/"evidence/return/receipt"
GATE_PIN = "08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec"
CHECKPOINT = ROOT/"evidence/checkpoint"
APP = """import sqlite3, sys, time
from pathlib import Path

role, state, payload = sys.argv[1:]
if role == "station":
    time.sleep(1.3)
    Path(state).write_text(payload)
elif role == "audit":
    with sqlite3.connect(state) as database:
        database.execute("INSERT INTO history(payload) VALUES (?)", (payload,))
else:
    raise SystemExit(1)
"""


def cli(*args):
    return subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *map(str, args)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)


class OperatorDiagnostics(unittest.TestCase):
    def stop(self, process):
        self.assertEqual(process.returncode, 3, (process.stdout, process.stderr))
        data = json.loads(process.stdout)
        self.assertEqual(set(data), {"status", "qualified", "error", "deployment"})
        self.assertEqual((data["status"], data["qualified"], data["deployment"]), (3, None, False))
        return data["error"]

    def test_usage_diagnostics_are_structured_without_argument_bytes(self):
        secret = "/private/operator-path-do-not-echo"
        cases = (("check-shared", "--json"),
                 ("example", secret, "--json"),
                 ("example", "field", "--json", secret),
                 ("example", "--plan", "--json"),
                 ("example", "--json=unwanted-value"),
                 ("capture-shared-app", "--app-timeout-seconds", secret, "--json"),
                 ("capture-shared-app", "--app-timeout-seconds", "31", "--json"),
                 ("capture-shared-app", "--app-timeout-seconds", "0", "--json"),
                 ("capture-shared-app", "--app-timeout-seconds", "1.5", "--json"))
        for args in cases:
            with self.subTest(args=args):
                result = cli(*args)
                error = self.stop(result)
                self.assertEqual(result.stderr, "")
                self.assertNotIn(secret, result.stdout)
                self.assertNotIn("unwanted-value", error)
                self.assertIn("from 1 to 30" if "--app-timeout-seconds" in args else "--help", error)
        plain = cli("example", secret)
        self.assertEqual(plain.returncode, 3)
        self.assertEqual(plain.stdout, "")
        self.assertIn("STOP: invalid invocation (exit 3)", plain.stderr)
        self.assertNotIn(secret, plain.stderr)
        literal = cli("example", "--", "--json")
        self.assertEqual((literal.returncode, literal.stdout), (3, ""))
        self.assertEqual(cli("example", "--help").returncode, 0)

    def test_pass_hold_and_unproven_keep_their_contract(self):
        pass_ = cli("example", "field", "--json")
        self.assertEqual(pass_.returncode, 0)
        self.assertEqual(json.loads(pass_.stdout)["qualified"], "inventory")
        hold = cli("check-gate", "--record", RETURNING, "--plan", "session-journal",
                   "--receipt", GATE_PIN, "--json")
        self.assertEqual(hold.returncode, 2)
        self.assertIsNone(json.loads(hold.stdout)["qualified"])
        invalid = cli("check-gate", "--record", RETURNING, "--plan", "session-journal",
                      "--receipt", "0"*64, "--json")
        self.assertIn("wrong gate receipt", self.stop(invalid))

    def test_bounded_native_serial_has_sanitized_reasons_without_booting(self):
        q = guest.Capture([], SimpleNamespace(stdout=SimpleNamespace(fileno=lambda: 1)))
        with mock.patch.object(guest.time, "monotonic", side_effect=[1, 77]):
            with self.assertRaises(diagnostics.Interrupted) as timeout:
                q.receive(b"fixed-ready", 75, "guest-readiness")
        self.assertEqual((timeout.exception.stage, timeout.exception.reason, timeout.exception.limit),
                         ("guest-readiness", "timeout", 75))
        with mock.patch.object(guest.select, "select", return_value=([q.vm.stdout], [], [])), \
                mock.patch.object(guest.os, "read", side_effect=[b"private serial test contents", b""]):
            with self.assertRaises(diagnostics.Interrupted) as closed:
                q.receive(b"fixed-response", 20)
        self.assertEqual((closed.exception.stage, closed.exception.reason, closed.exception.limit),
                         ("guest-command", "serial-ended", None))
        self.assertNotIn("private serial", str(closed.exception))
        self.assertEqual(q.records, [])

    def test_interrupted_native_capture_cannot_be_verified_or_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = Path(tmp)/"trial"
            trial.mkdir()
            request = trial/"request.json"
            previous = (ARCHIVE/"trial/request.json").read_bytes()
            request.write_bytes(previous)
            args = ["--record", str(ARCHIVE/"source"), "--receipt", SOURCE,
                    "--plan", "session-latest", "--trial", str(trial), "--run", RUN, "--json"]
            start = ["run-shared", *args, "--guest", str(Path(tmp)/"never-opened")]
            with mock.patch.object(shared.imported, "check_guest"), \
                    mock.patch.object(shared.guest, "boot_guest", side_effect=KeyboardInterrupt) as spy, \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(rollback.main(start), 3)
                self.assertEqual(spy.call_count, 1)
            self.assertIn("interrupted by operator", json.loads(out.getvalue())["error"])
            marker = trial/diagnostics.MARKER
            raw = marker.read_bytes()
            self.assertEqual(json.loads(raw), dict(schema="qnx-capture-interruption/1",
                  role="native-guest", stage="shared-rehearsal", reason="operator-interrupt",
                  qualification_evidence=False,
                  next_step="Keep this output unchanged; use a fresh approved capture after checking the lab."))
            self.assertNotIn(str(tmp).encode(), raw)
            self.assertEqual(request.read_bytes(), previous)
            self.assertEqual((trial/"result.json").read_bytes(), b"")
            next_try = cli(*start)
            self.assertIn("shared trial files", self.stop(next_try))
            sealed = cli("check-shared", *args, "--result", RESULT)
            self.assertIn("shared trial files", self.stop(sealed))
            self.assertEqual(marker.read_bytes(), raw)

    def test_approved_host_timeout_abandons_scratch_and_fresh_attempt_can_pass(self):
        trial = CHECKPOINT/"empty"
        with tempfile.TemporaryDirectory(prefix="rp-diagnostics-test-") as tmp:
            root = Path(tmp)
            app = root/"trusted-local.py"
            app.write_text(APP)
            station, audit = root/"station.txt", root/"audit.sqlite"
            request = json.loads((trial/"request.json").read_bytes())
            station.write_text("prior")
            db = sqlite3.connect(audit)
            try:
                db.execute("CREATE TABLE history(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
                db.commit()
            finally:
                db.close()
            originals = {p: p.read_bytes() for p in (app, station, audit)}
            job = root/"job.json"
            job.write_text(json.dumps(dict(schema="qnx-host-rehearsal-job/1",
                station=dict(read={"kind":"text"}, before="prior", expected=request["station"]["current"],
                             argv=["station", {"input":"state"}, {"input":"payload"}]),
                audit=dict(read={"kind":"sqlite-rows", "table":"history", "column":"payload", "order":"id"},
                           before=[], argv=["audit", {"input":"state"}, {"input":"payload"}]))))
            def digest(path):
                return sha256(path.read_bytes()).hexdigest()
            def flow(session, *extra):
                return cli("rehearse-shared-app", "--record", CHECKPOINT/"source",
                           "--receipt", request["source"], "--trial", trial,
                           "--plan", request["plan"], "--run", digest(trial/"request.json"),
                           "--result", digest(trial/"result.json"), "--job", job,
                           "--session", session, "--station-state", station, "--audit-state", audit,
                           "--trusted-app", app, "--json", *extra)
            prior = root/"stopped"
            misuse = flow(prior, "--prepare", "--app-timeout-seconds", "1")
            self.assertIn("omit it with --prepare", self.stop(misuse))
            self.assertFalse(prior.exists())
            prep = flow(prior, "--prepare")
            self.assertEqual(prep.returncode, 0, (prep.stdout, prep.stderr))
            approval = json.loads(prep.stdout)["app_run"]
            stopped = flow(prior, "--approve-app-run", approval, "--app-timeout-seconds", "1")
            self.assertIn("station local command timed out after 1 seconds", self.stop(stopped))
            mark = prior/diagnostics.MARKER
            raw = mark.read_bytes()
            value = json.loads(raw)
            self.assertEqual((value["role"], value["stage"], value["reason"], value["timeout_seconds"]),
                             ("station", "app-invocation", "timeout", 1))
            self.assertFalse(value["qualification_evidence"])
            self.assertNotIn(str(root).encode(), raw)
            self.assertFalse((prior/"receipt-pins.json").exists())
            self.assertEqual(list((prior/"readbacks").iterdir()), [])
            self.assertIn("unsealed or partial evidence",
                          self.stop(flow(prior, "--approve-app-run", approval, "--app-timeout-seconds", "4")))
            (prior/"readbacks").rename(prior/"archived-unsealed-readbacks")
            self.assertIn("unsealed or partial evidence",
                          self.stop(flow(prior, "--approve-app-run", approval, "--app-timeout-seconds", "4")))
            fresh = root/"fresh"
            prep = flow(fresh, "--prepare")
            self.assertEqual(prep.returncode, 0, (prep.stdout, prep.stderr))
            new_approval = json.loads(prep.stdout)["app_run"]
            self.assertNotEqual(approval, new_approval)
            passed = flow(fresh, "--approve-app-run", new_approval, "--app-timeout-seconds", "4")
            self.assertEqual(passed.returncode, 0, (passed.stdout, passed.stderr))
            self.assertFalse((fresh/diagnostics.MARKER).exists())
            self.assertTrue((fresh/"receipt-pins.json").exists())
            self.assertEqual({p: p.read_bytes() for p in originals}, originals)
            self.assertEqual(mark.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
