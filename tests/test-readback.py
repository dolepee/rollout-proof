"""Stock readback boundaries; ordinary app state files only."""
from pathlib import Path
import argparse
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import readback, shared_app
from recovery.contract import digest

SQL = dict(kind="sqlite-rows", table="manifest", column="route", order="event")
NATIVE = ROOT/"evidence/checkpoint"
PINS = ["--record", NATIVE/"source", "--receipt", "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f",
        "--plan", "session-journal", "--trial", NATIVE/"empty",
        "--run", "2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
        "--result", "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"]


class Readback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.board = self.path/"board.json"
        self.db = self.path/"manifest.sqlite"
        self.board.write_text('{"last":{"door":"door-02"}}\n')
        self.sql("CREATE TABLE manifest(event INTEGER PRIMARY KEY,route TEXT NOT NULL)")
        self.profile = dict(schema=readback.PROFILE, station=dict(
            read=dict(kind="json-field", keys=["last", "door"]), before="door-02",
            expected="door-07", baseline=digest(self.board.read_bytes())), audit=dict(
            read=SQL.copy(), before=[], baseline=digest(self.db.read_bytes())))
        self.spec = self.path/"profile.json"
        self.spec.write_text(json.dumps(self.profile))

    def sql(self, text):
        db = sqlite3.connect(self.db)
        try:
            db.executescript(text)
        finally:
            db.close()

    def cli(self, mode, *opt):
        return subprocess.run([sys.executable,"-BS", str(ROOT/"rollback.py"),mode,
                               *map(str,PINS + list(opt)),"--json"],
                              stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=20)

    def test_readers_do_not_change_state_and_preserve_repeats_and_zeroes(self):
        self.sql("INSERT INTO manifest VALUES(2,'07'),(1,'04'),(3,'07')")
        before = self.db.read_bytes()
        rows = readback.sample(self.db,"audit",SQL)
        self.assertEqual(rows,dict(snapshot=digest(before),value=["04","07","07"]))
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(readback.sample(self.board,"station",self.profile["station"]["read"])["value"],"door-02")
        text = self.path/"text"
        text.write_bytes(b"door-07\r\n")
        self.assertEqual(readback.sample(text,"station",{"kind":"text"})["value"],"door-07")
        text.write_bytes(b"door-07\n\r\n")
        with self.assertRaises(ValueError):
            readback.sample(text,"station",{"kind":"text"})

    def test_sqlite_scalar_requires_one_text_row(self):
        select = dict(SQL,kind="sqlite-value")
        with self.assertRaises(ValueError):
            readback.sample(self.db,"station",select)
        self.sql("INSERT INTO manifest VALUES(1,'door-07')")
        self.assertEqual(readback.sample(self.db,"station",select)["value"],"door-07")
        self.sql("INSERT INTO manifest VALUES(2,'door-08')")
        with self.assertRaises(ValueError):
            readback.sample(self.db,"station",select)

    def test_no_custom_sql_unsupported_ext_declared_profiles_reject(self):
        for spec in (dict(kind="command",cmd="unsupported"),dict(SQL,sql="unsupported"),
                     dict(SQL,table="invalid.name"),dict(SQL,column="event")):
            cfg = json.loads(json.dumps(self.profile))
            cfg["audit"]["read"] = spec
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                readback.roles(cfg)

    def test_sqlite_view_missing_or_virtual_stops(self):
        self.sql("CREATE VIEW projection AS SELECT event, route FROM manifest")
        for select in (dict(SQL,table="projection"),dict(SQL,column="unknown"),
                       dict(SQL,table="missing"),dict(SQL,order="route")):
            with self.subTest(select=select), self.assertRaises(ValueError):
                readback.sample(self.db,"audit",select)

    def test_sqlite_bound_and_closed_snapshot(self):
        self.sql("INSERT INTO manifest(route) VALUES " + ",".join("('x')" for _ in range(33)))
        with self.assertRaisesRegex(ValueError,"at most 32"):
            readback.sample(self.db,"audit",SQL)
        self.sql("DELETE FROM manifest; PRAGMA journal_mode=WAL")
        with self.assertRaisesRegex(ValueError,"not WAL"):
            readback.sample(self.db,"audit",SQL)
        wal = Path(str(self.db)+"-wal")
        wal.touch()
        with self.assertRaisesRegex(ValueError,"sidecar"):
            readback.sample(self.db,"audit",SQL)

    def test_file_malformed_and_symlink_stops(self):
        link=self.path/"link"
        link.symlink_to(self.board)
        with self.assertRaises(OSError):
            readback.sample(link,"station",self.profile["station"]["read"])
        bad=self.path/"bad"
        bad.write_bytes(b"{" + b" "*(readback.LIMIT+1))
        with self.assertRaisesRegex(ValueError,"oversized"):
            readback.sample(bad,"station",self.profile["station"]["read"])
        self.board.write_text('{"last":{"door":"door-02","door":"door-07"}}')
        with self.assertRaises(ValueError):
            readback.sample(self.board,"station",self.profile["station"]["read"])
        with self.assertRaisesRegex(ValueError,"SQLite rollback-journal"):
            readback.sample(self.board,"audit",SQL)

    def test_prepare_pins_independent_baseline_and_capture_aborts_without_receipt(self):
        flags = ["--readback-profile", self.spec, "--station-state", self.board, "--audit-state", self.db]
        good = self.path/"good"
        plan = self.cli("shared-app-plan", *flags, "--out", good)
        self.assertEqual(plan.returncode,0,plan.stdout)
        prep = json.loads(plan.stdout)
        self.assertEqual(prep["request"]["policy"]["station"]["baseline"],self.profile["station"]["baseline"])
        for role in ("station","audit"):
            self.assertTrue(prep["request"]["policy"][role]["observer"])
        stopped = self.path/"stopped"
        closed = self.cli("capture-shared-app",*flags,"--app-request",good/"request.json","--app-run",prep["app_run"],
                          "--out",stopped)
        self.assertEqual(closed.returncode,3,closed.stdout)
        self.assertEqual(list(stopped.iterdir()),[])
        self.board.write_text('{"last":{"door":"door-02"},"different_map":true}\n')
        bad = self.cli("shared-app-plan", *flags, "--out", self.path/"not-created")
        self.assertEqual(bad.returncode,3,bad.stdout)
        self.assertIn("approved snapshot",bad.stdout)
        self.assertFalse((self.path/"not-created").exists())

    def test_manual_capture_eof_check_finishes_with_inherited_input_open(self):
        reader, writer = os.pipe()
        try:
            result = subprocess.run(
                [sys.executable, "-BS", __file__,
                 "Readback.test_prepare_pins_independent_baseline_and_capture_aborts_without_receipt"],
                stdin=reader, capture_output=True, text=True, timeout=10)
        finally:
            os.close(reader)
            os.close(writer)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_wrong_adapter_stops_before_recording(self):
        flags = ["--readback-profile",self.spec,"--station-state",self.board,"--audit-state",self.db]
        plan = self.cli("shared-app-plan",*flags,"--out",self.path/"approved")
        self.assertEqual(plan.returncode,0,plan.stdout)
        run=json.loads(plan.stdout)["app_run"]
        self.profile["station"]["read"]["keys"]=["elsewhere"]
        self.spec.write_text(json.dumps(self.profile))
        p=self.cli("capture-shared-app", *flags,"--app-request",self.path/"approved/request.json","--app-run",run,
                   "--out",self.path/"wrong")
        self.assertEqual(p.returncode,3,p.stdout)
        self.assertIn("approved observer",p.stdout)
        self.assertFalse((self.path/"wrong").exists())

    def test_plain_diagnostic_uses_bounded_escaped_saved_and_expected_without_json_schema_change(self):
        req = argparse.Namespace(json=False,app_run="run",station_receipt="s",audit_receipt="a")
        broker = dict(plan="session-journal",result="broker",audit_history=["pocket"]*3)
        observed = {"station":[dict(value=v) for v in ("door-02","door-04","door-07","door-07")],
                    "audit":[dict(value=v) for v in ([],["pocket"],["pocket"],["pocket"],["pocket"])]}
        policies = {"station":{"expected":"door-07"},"audit":{"before":[]}}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status=shared_app.report(req,broker,2,{"station":[1],"audit":[2,3]},observed,policies)
        self.assertEqual(status,2)
        report=out.getvalue()
        self.assertIn('station first mismatch at commit 1: saved "door-04", expected "door-07"',report)
        self.assertIn('station after reopening (now matches): saved "door-07", expected "door-07"',report)
        self.assertIn('audit first mismatch at commit 2: saved 1 entries, expected 2; entry 2: saved <missing>, expected "pocket"',report)
        self.assertIn('audit after reopening: saved 1 entries, expected 3',report)
        self.assertNotIn("\x1b",shared_app.short_value("\x1b"+"A"*512))
        self.assertLessEqual(len(shared_app.short_value("é"*512)),96)
        req.json=True
        with contextlib.redirect_stdout(io.StringIO()) as out:
            shared_app.report(req,broker,2,{"station":[1],"audit":[2,3]},observed,policies)
        data=json.loads(out.getvalue())
        self.assertEqual(data["errors"],{"station":[1],"audit":[2,3]})
        self.assertNotIn("expected",data)
        self.assertIsNone(data["qualified"])


if __name__ == "__main__":
    unittest.main()
