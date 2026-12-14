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


FLAG_APP = """import argparse, sqlite3
from pathlib import Path

p = argparse.ArgumentParser()
cmd = p.add_subparsers(dest="cmd", required=True)
station = cmd.add_parser("choose")
station.add_argument("--catalog", required=True, type=Path)
station.add_argument("--section", required=True)
audit = cmd.add_parser("record")
audit.add_argument("section")
audit.add_argument("--ledger", required=True, type=Path)
a = p.parse_args()
if a.cmd == "choose":
    if a.catalog.read_text() != "stale":
        a.catalog.write_text({"pocket":"shelf-17", "folio":"shelf-81"}[a.section])
else:
    with sqlite3.connect(a.ledger) as db:
        db.execute("INSERT INTO records(route) VALUES (?)", (a.section,))
"""
INVOCATION = {
    "schema": "qnx-host-invocation-profile/1",
    "station": ["choose", {"input": "state", "equals": "--catalog"}, "--section", {"input": "payload"}],
    "audit": ["record", {"input": "payload"}, "--ledger", {"input": "state"}],
}


STATION_APP = """import argparse
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("label")
p.add_argument("--board", required=True, type=Path)
a = p.parse_args()
if a.board.read_text() != "stale":
    a.board.write_text({"pocket":"shelf-17", "folio":"shelf-81"}[a.label])
"""
AUDIT_APP = """import argparse, sqlite3

p = argparse.ArgumentParser()
p.add_argument("--ledger", required=True)
p.add_argument("--append", required=True)
a = p.parse_args()
with sqlite3.connect(a.ledger) as db:
    db.execute("INSERT INTO records(route) VALUES (?)", (a.append,))
"""
SPLIT_INVOCATION = {
    "schema":"qnx-host-invocation-profile/1",
    "station":[{"input":"payload"},"--board",{"input":"state"}],
    "audit":["--ledger",{"input":"state"},"--append",{"input":"payload"}],
}


# Interpose on this test subprocess only. Run the normal argument parser and
# CLI, while making even a read of either real starting file observable.
GUARDED_CLI = """import os, runpy, sys
station, audit, launcher = sys.argv[1:4]
guarded = {os.path.abspath(p) for p in (station, audit)}

def guard(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        if os.path.abspath(os.fsdecode(args[0])) in guarded:
            raise AssertionError("audit: opened starting app state before execution preflight")
    if event == "subprocess.Popen":
        raise AssertionError("audit: started child with invalid execution inputs")

sys.addaudithook(guard)
sys.argv[:] = sys.argv[3:]
sys.path.insert(0, os.path.dirname(launcher))
runpy.run_path(launcher, run_name="__main__")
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
        self.inv = self.root/"argv.json"

    def cli(self, mode, *args, trial="empty", guard_state=False):
        run, result = PINS[trial]
        pins = ["--record", ROOT/"evidence/checkpoint/source", "--receipt", SRC,
                "--trial", ROOT/"evidence/checkpoint"/trial, "--plan", "session-journal",
                "--run", run, "--result", result]
        launcher = ["-c", GUARDED_CLI, str(self.station), str(self.db)] if guard_state else []
        p = subprocess.run([sys.executable,"-BS",*launcher,str(ROOT/"rollback.py"),mode,*map(str,pins+list(args)),"--json"],
                           stdin=subprocess.DEVNULL,capture_output=True,text=True,
                           env=dict(os.environ,ROLLOUT_TEST_CANARY="do not inherit"),timeout=20)
        self.assertNotIn("AssertionError: audit:",p.stderr)
        return p.returncode,json.loads(p.stdout),p.stderr

    def flags(self):
        return ["--readback-profile",self.profile,"--station-state",self.station,"--audit-state",self.db]

    def prep(self, before="initial", profiled=False):
        request = self.root/"request"
        self.station.write_text(before)
        self.profile.write_text(json.dumps(dict(
            schema="qnx-readback-profile/1",
            station=dict(read=dict(kind="text"),baseline=sha(self.station),before=before,expected="shelf-17"),
            audit=dict(read=dict(kind="sqlite-rows",table="records",column="route",order="id"),
                       baseline=sha(self.db),before=[]))))
        options = []
        if profiled:
            self.app.write_text(FLAG_APP)
            self.inv.write_text(json.dumps(INVOCATION))
            options = ["--invocation-profile",self.inv,"--invocation-profile-sha256",sha(self.inv)]
        p = self.cli("shared-app-plan",*self.flags(),"--trusted-app",self.app,
                     "--trusted-app-sha256",sha(self.app),"--out",request,*options)
        self.assertEqual(p[0],0,p)
        return dict(request=request/"request.json",run=p[1]["app_run"],out=self.root/"observed")

    def capture(self, approval, *, app=True, profiled=False, guard_state=False):
        return self.cli("capture-shared-app",*self.flags(),"--app-request",approval["request"],
                        "--app-run",approval["run"],"--out",approval["out"],
                        *(["--trusted-app",self.app] if app else []),
                        *(["--invocation-profile",self.inv] if profiled else []), guard_state=guard_state)

    def verify(self, approval, station_pin, audit_pin):
        return self.cli("check-shared-app","--app-request",approval["request"],"--app-run",approval["run"],
                        "--station",approval["out"]/"station.json","--station-receipt",station_pin,
                        "--audit",approval["out"]/"audit.json","--audit-receipt",audit_pin)

    def decision(self, before, expected, profiled=False):
        a = self.prep(before, profiled)
        originals = [sha(self.station),sha(self.db)]
        rc, out, err = self.capture(a, profiled=profiled)
        self.assertEqual(rc,0,(out,err))
        self.assertNotIn("type OBSERVE",err)
        self.assertEqual([sha(self.station),sha(self.db)], originals)
        self.assertEqual(out["host_runner"]["entry_sha256"],sha(self.app))
        # Offline verification must not need the entry point, interpreter
        # fingerprint process, or the state files after the trusted run.
        if profiled:
            self.assertEqual(out["host_runner"]["kind"],hostapp.PROFILE_KIND)
            self.assertEqual(out["host_runner"]["invocation_sha256"],sha(self.inv))
            self.inv.unlink()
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

    def test_profile_runs_two_existing_flag_layouts_without_a_wrapper(self):
        report = self.decision("initial",0,profiled=True)
        self.assertEqual(report["readbacks"]["station"][-1]["value"],"shelf-17")
        self.assertEqual(report["host_runner"]["kind"],hostapp.PROFILE_KIND)

    def test_profiled_exit_zero_still_holds_for_silent_stale_effect(self):
        report = self.decision("stale",2,profiled=True)
        self.assertEqual(report["errors"],{"station":[1,2,3]})

    def test_incompatible_or_changed_profile_stops_before_observation(self):
        approved = self.prep(profiled=True)
        rc, out, _ = self.capture(approved, profiled=False)
        self.assertEqual(rc,3,out)
        self.assertFalse(approved["out"].exists())
        self.inv.write_bytes(self.inv.read_bytes()+b"\n")
        rc, out, _ = self.capture(approved, profiled=True)
        self.assertEqual(rc,3,out)
        self.assertIn("differs from its separately approved SHA256",out["error"])
        self.assertFalse(approved["out"].exists())

    def test_malformed_or_extra_operand_profiles_stop_before_preparation(self):
        p = self.prep()
        request = self.root/"unprepared"
        good = copy.deepcopy(INVOCATION)
        self.inv.write_text(json.dumps(good))
        options = ("shared-app-plan",*self.flags(),"--trusted-app",self.app,
                   "--trusted-app-sha256",sha(self.app),"--out",request,"--invocation-profile",self.inv)
        rc,out,_ = self.cli(*options)
        self.assertEqual(rc,3,out)
        self.assertFalse(request.exists())
        for value in (["choose","/tmp/no",{"input":"state"},{"input":"payload"}],
                      ["choose","https://invalid",{"input":"state"},{"input":"payload"}],
                      ["choose","interpolate=tag",{"input":"state"},{"input":"payload"}],
                      ["choose",";","eval",{"input":"state"},{"input":"payload"}],
                      ["choose",{"input":"state"},{"input":"state"},{"input":"payload"}],
                      ["choose",{"input":"state"},{"input":"shell"}],
                      ["choose",{"input":"state","equals":"tag"},{"input":"payload"}],
                      ["choose","--",{"input":"state","equals":"--catalog"},{"input":"payload"}]):
            with self.subTest(args=value):
                bad = dict(good,station=value)
                self.inv.write_text(json.dumps(bad))
                rc,out,_ = self.cli(*options,"--invocation-profile-sha256",sha(self.inv))
                self.assertEqual(rc,3,out)
                self.assertFalse(request.exists())
        # A legacy fixed-operand run does not silently adopt a profile.
        rc,out,_ = self.capture(p,profiled=True)
        self.assertEqual(rc,3,out)
        self.assertFalse(p["out"].exists())

    def test_held_broker_does_not_read_even_supplied_profile(self):
        rc, out, _ = self.cli("capture-shared-app", "--readback-profile",self.root/"missing",
                              "--station-state",self.root/"missing","--audit-state",self.root/"missing",
                              "--app-request",self.root/"missing","--app-run","0"*64,
                              "--trusted-app",self.root/"missing.py","--invocation-profile",self.root/"missing-args",
                              "--out",self.root/"not-created",trial="pending")
        self.assertEqual(rc,2,out)
        self.assertFalse((self.root/"not-created").exists())

    def split_prep(self, before="initial"):
        self.prep(before)
        station, audit = self.root/"board.py", self.root/"ledger.py"
        station.write_text(STATION_APP)
        audit.write_text(AUDIT_APP)
        self.inv.write_text(json.dumps(SPLIT_INVOCATION))
        root = self.root/"split-request"
        flags = ["--station-app",station,"--audit-app",audit]
        rc,out,_ = self.cli("shared-app-plan",*self.flags(),*flags,
                            "--station-app-sha256",sha(station),"--audit-app-sha256",sha(audit),
                            "--invocation-profile",self.inv,"--invocation-profile-sha256",sha(self.inv),
                            "--out",root)
        self.assertEqual(rc,0,out)
        self.assertEqual(out["request"]["runner"]["entry_sha256"],dict(station=sha(station),audit=sha(audit)))
        return dict(request=root/"request.json",run=out["app_run"],out=self.root/"observed",apps=(station,audit))

    def split_capture(self, a, *, swapped=False, extra=(), guard_state=False):
        station,audit = reversed(a["apps"]) if swapped else a["apps"]
        return self.cli("capture-shared-app",*self.flags(),"--app-request",a["request"],"--app-run",a["run"],
                        "--station-app",station,"--audit-app",audit,"--invocation-profile",self.inv,
                        "--out",a["out"],*extra,guard_state=guard_state)

    def test_separate_cli_programs_use_explicit_role_pins_and_offline_check(self):
        a = self.split_prep()
        rc,out,err = self.split_capture(a)
        self.assertEqual(rc,0,(out,err))
        self.assertNotIn("type OBSERVE",err)
        self.assertEqual(out["host_runner"]["kind"],hostapp.SPLIT_KIND)
        pins = dict(zip(("station","audit"),map(sha,a["apps"])))
        self.assertEqual(out["host_runner"]["entry_sha256"],pins)
        for path in (*a["apps"],self.inv,self.station,self.db):
            path.unlink()
        rc,result,err = self.verify(a,out["receipts"]["station"],out["receipts"]["audit"])
        self.assertEqual(rc,0,(result,err))
        self.assertEqual(result["readbacks"]["station"][-1]["value"],"shelf-17")
        self.assertEqual(result["readbacks"]["audit"][-1]["value"],["pocket"]*3)

    def test_split_program_wrong_effect_still_holds(self):
        a = self.split_prep("stale")
        rc,out,_ = self.split_capture(a)
        self.assertEqual(rc,0,out)
        rc,result,_ = self.verify(a,out["receipts"]["station"],out["receipts"]["audit"])
        self.assertEqual(rc,2,result)
        self.assertEqual(result["errors"],{"station":[1,2,3]})

    def test_split_programs_reject_role_swap_partial_and_mixed_inputs(self):
        a = self.split_prep()
        rc,out,_ = self.split_capture(a,swapped=True)
        self.assertEqual(rc,3,out)
        self.assertIn("separately approved SHA256",out["error"])
        self.assertFalse(a["out"].exists())
        rc,out,_ = self.split_capture(a,extra=("--trusted-app",self.app))
        self.assertEqual(rc,3,out)
        self.assertFalse(a["out"].exists())
        rc,out,_ = self.cli("capture-shared-app",*self.flags(),"--app-request",a["request"],"--app-run",a["run"],
                            "--station-app",a["apps"][0],"--invocation-profile",self.inv,"--out",a["out"])
        self.assertEqual(rc,3,out)
        self.assertFalse(a["out"].exists())
        rc,out,_ = self.cli("shared-app-plan",*self.flags(),"--station-app",a["apps"][0],
                            "--audit-app",a["apps"][1],"--station-app-sha256",sha(a["apps"][0]),
                            "--audit-app-sha256",sha(a["apps"][1]),"--out",a["out"])
        self.assertEqual(rc,3,out)
        self.assertFalse(a["out"].exists())

    def test_changed_profile_stops_before_any_starting_state_open_or_child(self):
        a = self.prep(profiled=True)
        pin = sha(self.inv)
        self.inv.write_bytes(self.inv.read_bytes() + b"\n")
        with self.subTest(action="prepare"):
            rc,out,_ = self.cli("shared-app-plan",*self.flags(),"--trusted-app",self.app,
                               "--trusted-app-sha256",sha(self.app),"--invocation-profile",self.inv,
                               "--invocation-profile-sha256",pin,"--out",a["out"],guard_state=True)
            self.assertEqual(rc,3,out)
            self.assertIn("invocation profile differs",out["error"])
        with self.subTest(action="capture"):
            rc,out,_ = self.capture(a,profiled=True,guard_state=True)
            self.assertEqual(rc,3,out)
            self.assertIn("invocation profile differs",out["error"])
        self.assertFalse(a["out"].exists())

    def test_swapped_sources_stop_before_any_starting_state_open_or_child(self):
        a = self.split_prep()
        station,audit = a["apps"]
        with self.subTest(action="prepare"):
            rc,out,_ = self.cli("shared-app-plan",*self.flags(),"--station-app",audit,"--audit-app",station,
                               "--station-app-sha256",sha(station),"--audit-app-sha256",sha(audit),
                               "--invocation-profile",self.inv,"--invocation-profile-sha256",sha(self.inv),
                               "--out",a["out"],guard_state=True)
            self.assertEqual(rc,3,out)
            self.assertIn("local app source differs",out["error"])
        with self.subTest(action="capture"):
            rc,out,_ = self.split_capture(a,swapped=True,guard_state=True)
            self.assertEqual(rc,3,out)
            self.assertIn("local app source differs",out["error"])
        self.assertFalse(a["out"].exists())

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
