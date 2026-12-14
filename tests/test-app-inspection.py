"""CLI coverage for opt-in schema hints and independently pinned broker gate."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f"
PINS = {
    "empty": ("2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
              "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"),
    "pending": ("e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66",
                "120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865"),
}
GUARD = """import os, runpy, sys
guard = os.path.abspath(sys.argv[1])
def audit(event, args):
    if event == 'subprocess.Popen' or event.startswith('socket.'):
        raise AssertionError('unexpected executable or socket')
    if event == 'open' and isinstance(args[0], (str, bytes)):
        if os.path.abspath(os.fsdecode(args[0])) == guard:
            raise AssertionError('opened guarded state')
sys.addaudithook(audit)
sys.argv[:] = sys.argv[2:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name='__main__')
"""


class Inspection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.station = self.root / "board.json"
        self.station.write_text(json.dumps({"notice": {"room": "fixture-private-room"},
                                            "workers": [{"value": "do-not-expand-array"}],
                                            "other": 3}))
        self.ledger = self.root / "events.sqlite"
        with sqlite3.connect(self.ledger) as db:
            db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, route TEXT, "
                       "marker TEXT DEFAULT 'fixture-private-default')")
            db.execute("CREATE TABLE ambiguous(a INTEGER, b INTEGER, name TEXT, PRIMARY KEY(a,b))")
            db.execute("CREATE VIEW hidden_hint AS SELECT route FROM events")
            db.execute("INSERT INTO events(route) VALUES (?)", ("fixture-private-ledger",))
        db.close()

    def broker(self, case="empty", result=None):
        run, saved_result = PINS[case]
        return ("--record", ROOT / "evidence/checkpoint/source", "--receipt", SOURCE, "--plan", "session-journal",
                "--trial", ROOT / "evidence/checkpoint" / case, "--run", run, "--result", result or saved_result)

    def cli(self, *options, guard=None):
        cmd = [sys.executable, "-BS"]
        if guard is not None:
            cmd.extend(("-c", GUARD, str(guard)))
        p = subprocess.run([*cmd, str(ROOT / "rollback.py"), "inspect-shared-app", "--json",
                            *map(str, options)], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=20)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.stderr, "")
        return p.returncode, json.loads(p.stdout), p.stdout

    def test_hints_are_names_not_values_or_exports(self):
        names = sorted(self.root.iterdir())
        rc, obj, out = self.cli("--station-state", self.station, "--audit-state", self.ledger, guard="")
        self.assertEqual(rc, 0, obj)
        self.assertIsNone(obj["broker"])
        hints = obj["schema_hints"]
        self.assertEqual(hints["station"]["reader_hints"], [{"kind": "json-field", "keys": ["notice", "room"]}])
        self.assertEqual(hints["audit"]["reader_kind"], "sqlite-rows")
        tables = {t["table"]: t for t in hints["audit"]["tables"]}
        self.assertEqual(tables["events"]["integer_primary_key"], "id")
        self.assertIsNone(tables["ambiguous"]["integer_primary_key"])
        self.assertNotIn("hidden_hint", tables)
        self.assertIn({"kind": "sqlite-rows", "table": "events", "column": "route", "order": "id"},
                      hints["audit"]["reader_hints"])
        self.assertFalse(any(h["table"] == "ambiguous" for h in hints["audit"]["reader_hints"]))
        self.assertIn({"name": "route", "declared_text": True}, tables["events"]["columns"])
        self.assertNotIn("fixture-private", out)
        self.assertNotIn("do-not-expand-array", out)
        self.assertEqual(names, sorted(self.root.iterdir()))

    def test_supported_text_and_sqlite_station_shapes(self):
        self.station.write_bytes(b"fixture-private-text\r\n")
        rc, obj, out = self.cli("--station-state", self.station)
        self.assertEqual(rc, 0, obj)
        self.assertEqual(obj["schema_hints"]["station"]["reader_hints"], [{"kind": "text"}])
        self.assertNotIn("fixture-private", out)
        rc, obj, _ = self.cli("--station-state", self.ledger)
        self.assertEqual(rc, 0, obj)
        self.assertEqual(obj["schema_hints"]["station"]["reader_kind"], "sqlite-value")
        self.station.write_bytes(b"line-one\nline-two\n")
        self.assertEqual(self.cli("--station-state", self.station)[0], 3)

    def test_open_or_symlink_state_is_refused(self):
        Path(str(self.ledger) + "-wal").touch()
        rc, obj, _ = self.cli("--audit-state", self.ledger)
        self.assertEqual(rc, 3, obj)
        self.assertIn("sidecar", obj["error"])
        link = self.root / "alias"
        link.symlink_to(self.station)
        self.assertEqual(self.cli("--station-state", link)[0], 3)

    def test_verify_exact_broker_and_give_actionable_mismatch(self):
        rc, obj, _ = self.cli(*self.broker(), "--station-state", self.station)
        self.assertEqual(rc, 0, obj)
        self.assertTrue(obj["broker"]["qualified"])
        self.assertEqual(obj["broker"]["result"], PINS["empty"][1])
        rc, obj, _ = self.cli(*self.broker(result="0" * 64), "--station-state", self.station, guard=self.station)
        self.assertEqual(rc, 3, obj)
        self.assertIn("saved source receipt, run and result", obj["error"])
        rc, obj, _ = self.cli("--receipt", SOURCE, "--station-state", self.station, guard=self.station)
        self.assertEqual(rc, 3, obj)
        self.assertIn("missing --record", obj["error"])

    def test_held_broker_does_not_open_explicit_state(self):
        rc, obj, _ = self.cli(*self.broker("pending"), "--station-state", self.station, guard=self.station)
        self.assertEqual(rc, 2, obj)
        self.assertFalse(obj["broker"]["qualified"])
        self.assertEqual(obj["schema_hints"], {})


if __name__ == "__main__":
    unittest.main()
