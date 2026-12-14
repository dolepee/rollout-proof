"""Trusted local runner entry points; no guests or live connections."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import hostapp, shared, shared_app
from recovery.contract import digest

SRC = "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f"
PINS = {
    "empty": ("2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
              "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"),
    "pending": ("e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66",
                "120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865"),
}

APP = """import os, sqlite3, sys
from pathlib import Path

role, state, item = sys.argv[1:]
assert "ROLLOUT_TEST_CANARY" not in os.environ
path = Path(state)
assert path.parent == Path.cwd()
assert item in ("pocket","folio")
if role == "station":
    before = path.read_text()
    if before == "missing":
        path.unlink()
    elif before == "exit":
        sys.exit(9)
    elif before != "stale":
        location = {"pocket":"shelf-17", "folio":"shelf-81"}
        path.write_text(location[item])
else:
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO records(route) VALUES (?)", (item,))
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Unattended(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root/"lookup.py"
        self.app.write_text(APP)
        self.station = self.root/"initial.txt"
        self.station.write_text("initial")
        self.db = self.root/"initial.sqlite"
        db = sqlite3.connect(self.db)
        try:
            db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY,route TEXT NOT NULL)")
            db.commit()
        finally:
            db.close()
        self.profile = self.root/"profile.json"

    def cli(self, mode, *args, trial="empty"):
        run, result = PINS[trial]
        pins = ["--record", ROOT/"evidence/checkpoint/source", "--receipt", SRC,
                "--trial", ROOT/"evidence/checkpoint"/trial, "--plan", "session-journal",
                "--run", run, "--result", result]
        p = subprocess.run([sys.executable,"-BS",str(ROOT/"rollback.py"),mode,*map(str,pins+list(args)),"--json"],
                           stdin=subprocess.DEVNULL,capture_output=True,text=True,
                           env=dict(os.environ,ROLLOUT_TEST_CANARY="do not inherit"),timeout=20)
        return p.returncode,json.loads(p.stdout),p.stderr

    def flags(self):
        return ["--readback-profile",self.profile,"--station-state",self.station,"--audit-state",self.db]

    def prep(self, before="initial"):
        request = self.root/"request"
        self.station.write_text(before)
        self.profile.write_text(json.dumps(dict(
            schema="qnx-readback-profile/1",
            station=dict(read=dict(kind="text"),baseline=sha(self.station),before=before,expected="shelf-17"),
            audit=dict(read=dict(kind="sqlite-rows",table="records",column="route",order="id"),
                       baseline=sha(self.db),before=[]))))
        p = self.cli("shared-app-plan",*self.flags(),"--trusted-app",self.app,
                     "--trusted-app-sha256",sha(self.app),"--out",request)
        self.assertEqual(p[0],0,p)
        return dict(request=request/"request.json",run=p[1]["app_run"],out=self.root/"observed")

    def capture(self, approval, *, app=True):
        return self.cli("capture-shared-app",*self.flags(),"--app-request",approval["request"],
                        "--app-run",approval["run"],"--out",approval["out"],
                        *(["--trusted-app",self.app] if app else []))

    def verify(self, approval, station_pin, audit_pin):
        return self.cli("check-shared-app","--app-request",approval["request"],"--app-run",approval["run"],
                        "--station",approval["out"]/"station.json","--station-receipt",station_pin,
                        "--audit",approval["out"]/"audit.json","--audit-receipt",audit_pin)

    def decision(self, before, expected):
        a = self.prep(before)
        originals = [sha(self.station),sha(self.db)]
        rc, out, err = self.capture(a)
        self.assertEqual(rc,0,(out,err))
        self.assertNotIn("type OBSERVE",err)
        self.assertEqual([sha(self.station),sha(self.db)], originals)
        self.assertEqual(out["host_runner"]["entry_sha256"],sha(self.app))
        # Offline verification must not need the entry point, interpreter
        # fingerprint process, or the state files after the trusted run.
        self.app.unlink()
        self.station.unlink()
        self.db.unlink()
        result = self.verify(a,out["receipts"]["station"],out["receipts"]["audit"])
        self.assertEqual(result[0],expected,result)
        self.assertEqual(result[1]["readbacks"]["audit"][-1]["value"],["pocket"]*3)
        self.assertEqual([v["exit_status"] for v in result[1]["readbacks"]["station"]
                          if v["stage"]=="commit"],[0,0,0])
        return result[1]

    def test_no_per_step_input_and_read_only_offline_verification(self):
        report = self.decision("initial",0)
        self.assertEqual(report["readbacks"]["station"][-1]["value"],"shelf-17")

    def test_exit_zero_does_not_hide_an_unchanged_wrong_station(self):
        report = self.decision("stale",2)
        self.assertEqual(report["errors"],{"station":[1,2,3]})
        self.assertEqual(report["readbacks"]["station"][-1]["value"],"stale")

    def test_missing_effect_does_not_seal_partial_receipts(self):
        a = self.prep("missing")
        rc,out,_ = self.capture(a)
        self.assertEqual(rc,3,out)
        self.assertIn("No such file",out["error"])
        self.assertEqual(list(a["out"].iterdir()),[])
        self.assertEqual(self.station.read_text(),"missing")

    def test_nonzero_app_exit_cannot_qualify(self):
        a = self.prep("exit")
        rc,out,_ = self.capture(a)
        self.assertEqual(rc,3,out)
        self.assertIn("local command failed (exit 9)",out["error"])
        self.assertEqual(list(a["out"].iterdir()),[])

    def test_explicit_path_and_pin_required_before_launch(self):
        a = self.prep()
        rc,out,_ = self.capture(a,app=False)
        self.assertEqual(rc,3,out)
        self.assertFalse(a["out"].exists())
        self.app.write_text(APP+"\n# incompatible revision")
        rc,out,_ = self.capture(a)
        self.assertEqual(rc,3,out)
        self.assertIn("separately approved SHA256",out["error"])
        self.assertFalse(a["out"].exists())

    def test_held_receipt_never_attempts_local_files(self):
        for mode,fields in (
            ("shared-app-plan",["--trusted-app-sha256","0"*64]),
            ("capture-shared-app",["--station-state",self.root/"missing","--audit-state",self.root/"missing",
                                   "--app-request",self.root/"missing","--app-run","0"*64]),
        ):
            rc,out,_=self.cli(mode,"--readback-profile",self.root/"missing","--trusted-app",self.root/"missing.py",
                              "--out",self.root/"not-created",*fields,trial="pending")
            self.assertEqual(rc,2,out)
            self.assertIn("broker",out["errors"])
            self.assertFalse((self.root/"not-created").exists())

    def test_only_positional_tokens_and_exact_exit_markers(self):
        for item in ("--switch","https://target","two words","", "../name", "a"*65):
            with self.subTest(item=item), self.assertRaises(ValueError):
                hostapp.token(item)
        a = self.prep()
        rc,out,_=self.capture(a)
        self.assertEqual(rc,0,out)
        path = a["out"]/"station.json"
        src = json.loads(path.read_bytes())
        for value in (False, None, 1):
            changed = copy.deepcopy(src)
            if value is None:
                changed["samples"][1].pop("exit_status")
            else:
                changed["samples"][1]["exit_status"]=value
            raw = shared.canonical(changed)
            path.write_bytes(raw)
            result = self.verify(a,digest(raw),out["receipts"]["audit"])
            self.assertEqual(result[0],3,result)
            self.assertIsNone(result[1]["qualified"])


if __name__ == "__main__":
    unittest.main()
