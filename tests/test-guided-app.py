"""Actual CLI tests for explicit approval, scoped replay and offline results."""
import hashlib
import json
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import hostapp

SOURCE_PIN = "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f"
BROKER_PINS = {
    "empty": ("2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
              "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"),
    "pending": ("e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66",
                "120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865"),
}
APP = """import argparse, sqlite3
from pathlib import Path

parser = argparse.ArgumentParser()
modes = parser.add_subparsers(dest="mode", required=True)
board = modes.add_parser("board")
board.add_argument("--file", required=True, type=Path)
board.add_argument("label")
log = modes.add_parser("book")
log.add_argument("--db", required=True, type=Path)
log.add_argument("--visit", required=True)
args = parser.parse_args()
if args.mode == "board":
    if args.file.read_text() != "frozen":
        args.file.write_text(args.label.upper())
else:
    with sqlite3.connect(args.db) as output:
        output.execute("INSERT INTO visits(label) VALUES (?)", (args.visit,))
"""
GUARD = """import os, runpy, sys
guarded = {os.path.abspath(p) for p in sys.argv[1:3] if p}
launcher = sys.argv[3]
def audit(event, args):
    if event == "subprocess.Popen":
        raise AssertionError("audit: child launch before express approval")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if os.path.abspath(os.fsdecode(args[0])) in guarded:
            raise AssertionError("audit: input opened before express approval")
sys.addaudithook(audit)
sys.argv[:] = sys.argv[3:]
sys.path.insert(0, os.path.dirname(launcher))
runpy.run_path(launcher, run_name="__main__")
"""


CHILD_WITNESS = """import atexit, os, runpy, subprocess, sys
children = []
class WatchedChild(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        children.append(self)
subprocess.Popen = WatchedChild

@atexit.register
def report():
    reaped = 0
    for child in children:
        try:
            os.kill(child.pid, 0)
        except ProcessLookupError:
            reaped += child.returncode is not None
    print("OWNED_CHILDREN_REAPED=%d/%d" % (reaped, len(children)), file=sys.stderr)

sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Guided(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.station = self.folder/"board.txt"
        self.station.write_text("initial")
        self.audit = self.folder/"audit.sqlite"
        with sqlite3.connect(self.audit) as db:
            db.execute("CREATE TABLE visits(id INTEGER PRIMARY KEY,label TEXT NOT NULL)")
        self.app = self.folder/"visit.py"
        self.app.write_text(APP)
        self.jobfile = self.folder/"job.json"
        self.session = self.folder/"session"
        self.job = {"schema":"qnx-host-rehearsal-job/1",
                    "station":{"read":{"kind":"text"},"before":"initial","expected":"POCKET",
                               "argv":["board",{"input":"state","equals":"--file"},{"input":"payload"}]},
                    "audit":{"read":{"kind":"sqlite-rows","table":"visits","column":"label","order":"id"},"before":[],
                             "argv":["book","--db",{"input":"state"},"--visit",{"input":"payload"}]}}
        self.save_job()

    def save_job(self):
        self.jobfile.write_text(json.dumps(self.job))

    def broker(self, trial):
        run,result = BROKER_PINS[trial]
        return ["--record",ROOT/"evidence/checkpoint/source","--receipt",SOURCE_PIN,
                "--trial",ROOT/"evidence/checkpoint"/trial,"--plan","session-journal",
                "--run",run,"--result",result]

    def cli(self, mode, *args, trial="empty", guard=None, human=False, witness_child=False):
        front = [sys.executable,"-BS"]
        if guard is not None:
            front += ["-c",GUARD,*[str(x) for x in guard]]
        elif witness_child:
            front += ["-c",CHILD_WITNESS]
        p = subprocess.run([*front,str(ROOT/"rollback.py"),mode,*map(str,self.broker(trial)+list(args)),*([] if human else ["--json"])],
                           capture_output=True,text=True,stdin=subprocess.DEVNULL,timeout=20)
        self.assertNotIn("AssertionError: audit:",p.stderr)
        return p.returncode,p.stdout if human else json.loads(p.stdout),p.stderr

    def flow(self, *extra, trial="empty", guard=None, source=None, human=False):
        args = ["--job",self.jobfile,"--session",self.session,"--station-state",self.station,"--audit-state",self.audit]
        if source is None:
            args += ["--trusted-app",self.app]
        else:
            args += source
        return self.cli("rehearse-shared-app",*args,*extra,trial=trial,guard=guard,human=human)

    def prep(self, **kwargs):
        rc,out,err=self.flow("--prepare",guard=("",""),**kwargs)
        self.assertEqual(rc,0,(out,err))
        self.assertTrue(out["prepared"])
        self.assertEqual(out["app_run"],sha(self.session/"approval/request.json"))
        self.assertFalse((self.session/"readbacks").exists())
        return out["app_run"]

    def test_prepare_approve_and_run_once_with_one_declared_job(self):
        before = [sha(p) for p in (self.app,self.station,self.audit)]
        run = self.prep()
        rc,report,err = self.flow("--approve-app-run",run)
        self.assertEqual(rc,0,(report,err))
        self.assertNotIn("OBSERVE",err)
        self.assertEqual(report["readbacks"]["station"][-1]["value"],"POCKET")
        self.assertEqual(report["readbacks"]["audit"][-1]["value"],["pocket"]*3)
        self.assertEqual(before,[sha(p) for p in (self.app,self.station,self.audit)])
        receipt_files = [self.session/"receipt-pins.json",
                         *(self.session/"readbacks"/(role + ".json") for role in ("station", "audit"))]
        saved_receipts = [sha(path) for path in receipt_files]
        pins=json.loads(receipt_files[0].read_text())
        rc,repeat,_=self.flow("--approve-app-run",run,guard=(self.station,self.audit))
        self.assertEqual(rc,3,repeat)
        self.assertIn("readback files and receipt pins are already present",repeat["error"])
        self.assertIn("retry does not verify them",repeat["error"])
        self.assertIn("fresh --session",repeat["error"])
        self.assertEqual(saved_receipts,[sha(path) for path in receipt_files])
        # The same receipts are usable for normal offline verification with no job, code or app state.
        for path in (self.jobfile, self.app, self.station, self.audit):
            path.unlink()
        rc,recheck,_=self.cli("check-shared-app","--app-request",self.session/"approval/request.json",
             "--app-run",pins["app_run"],"--station",self.session/"readbacks/station.json",
             "--station-receipt",pins["receipts"]["station"],"--audit",self.session/"readbacks/audit.json",
             "--audit-receipt",pins["receipts"]["audit"],guard=("",""))
        self.assertEqual((rc,recheck),(0,report))

    def test_aborted_app_leaves_no_receipts_and_requires_fresh_session(self):
        self.app.write_text(APP.replace("args.file.write_text(args.label.upper())",
                                        "args.file.write_text(args.label.upper())\n        raise SystemExit(7)"))
        original = [sha(p) for p in (self.app, self.station, self.audit)]
        run = self.prep()
        rc, failed, _ = self.flow("--approve-app-run",run)
        self.assertEqual(rc,3,failed)
        self.assertIn("local command failed (exit 7)",failed["error"])
        abandoned = self.session
        self.assertEqual(list((abandoned/"readbacks").iterdir()),[])
        self.assertFalse((abandoned/"receipt-pins.json").exists())
        rc, repeat, _ = self.flow("--approve-app-run",run,guard=(self.station,self.audit))
        self.assertEqual(rc,3,repeat)
        self.assertIn("unsealed or partial evidence",repeat["error"])
        self.assertIn("--prepare with a fresh --session",repeat["error"])
        self.assertNotIn("already present",repeat["error"])
        self.assertEqual(list((abandoned/"readbacks").iterdir()),[])
        self.assertFalse((abandoned/"receipt-pins.json").exists())
        self.assertEqual(sha(abandoned/"approval/request.json"),run)
        self.assertEqual(original,[sha(p) for p in (self.app, self.station, self.audit)])

        # Recovery means a fresh approval, not continuing or cleaning an old folder.
        self.app.write_text(APP)
        self.session = self.folder/"fresh session"
        fresh = self.prep()
        self.assertNotEqual(fresh,run)
        rc, out, _ = self.flow("--approve-app-run",fresh)
        self.assertEqual(rc,0,out)
        self.assertTrue((self.session/"receipt-pins.json").is_file())
        self.assertEqual(list((abandoned/"readbacks").iterdir()),[])

    def test_app_timeout_reaps_owned_child_and_hides_launch_details(self):
        label = "test-note-do-not-echo"
        self.app.write_text(APP.replace("import argparse, sqlite3", "import argparse, sqlite3, time")
                               .replace('board.add_argument("label")',
                                        'board.add_argument("label")\nboard.add_argument("--operator-note")')
                               .replace("args.file.write_text(args.label.upper())",
                                        "args.file.write_text(args.label.upper())\n        time.sleep(30)"))
        self.job["station"]["argv"] += ["--operator-note", label]
        self.save_job()
        originals = [sha(p) for p in (self.app, self.station, self.audit)]
        run = self.prep()
        rc,out,err = self.cli("rehearse-shared-app", "--approve-app-run",run,
                              "--job",self.jobfile,"--session",self.session,
                              "--station-state",self.station,"--audit-state",self.audit,
                              "--trusted-app",self.app,witness_child=True)
        self.assertEqual(rc,3,(out,err))
        self.assertIn("OWNED_CHILDREN_REAPED=1/1",err)
        self.assertIn("station local command timed out after %g seconds" % hostapp.TIMEOUT,out["error"])
        self.assertIn("finishes synchronously",out["error"])
        for local in (label,"--operator-note",sys.executable,str(self.station),"rollout-host-app-","approved.py"):
            self.assertNotIn(local,out["error"])
            self.assertNotIn(local,err)
        self.assertEqual(list((self.session/"readbacks").iterdir()),[])
        self.assertFalse((self.session/"receipt-pins.json").exists())
        self.assertEqual(originals,[sha(p) for p in (self.app, self.station,self.audit)])
        rc,retry,_=self.flow("--approve-app-run",run,guard=(self.station,self.audit))
        self.assertEqual(rc,3,retry)
        self.assertIn("unsealed or partial evidence",retry["error"])
        self.assertIn("fresh --session",retry["error"])

    def test_partial_or_inconsistent_session_artifacts_are_not_reused(self):
        for case in ("readback-only", "pins-only", "dangling-readbacks", "unverified-set"):
            with self.subTest(case=case):
                self.session = self.folder/case
                run = self.prep()
                pins = self.session/"receipt-pins.json"
                readbacks = self.session/"readbacks"
                if case == "readback-only":
                    readbacks.mkdir()
                    evidence = readbacks/"station.json"
                    evidence.write_bytes(b"partial, unreviewed")
                elif case == "pins-only":
                    evidence = pins
                    evidence.write_bytes(b"not a verified receipt set")
                elif case == "dangling-readbacks":
                    evidence = readbacks
                    evidence.symlink_to("missing-output")
                else:
                    readbacks.mkdir()
                    evidence = pins
                    pins.write_bytes(b"not a verified receipt set")
                    for role in ("station", "audit"):
                        (readbacks/(role + ".json")).write_bytes(b"unreviewed")
                rc, out, _ = self.flow("--approve-app-run",run,guard=(self.station,self.audit))
                self.assertEqual(rc,3,out)
                self.assertIn("retry does not verify them" if case == "unverified-set"
                              else "unsealed or partial evidence",out["error"])
                self.assertIn("--prepare with a fresh --session",out["error"])
                self.assertEqual(sha(self.session/"approval/request.json"),run)
                if case == "readback-only":
                    self.assertEqual(evidence.read_bytes(),b"partial, unreviewed")
                    self.assertFalse(pins.exists())
                elif case == "pins-only":
                    self.assertEqual(evidence.read_bytes(),b"not a verified receipt set")
                    self.assertFalse(readbacks.exists())
                elif case == "dangling-readbacks":
                    self.assertEqual(evidence.readlink(),Path("missing-output"))
                    self.assertFalse(pins.exists())
                else:
                    self.assertEqual(pins.read_bytes(),b"not a verified receipt set")
                    self.assertEqual({p.read_bytes() for p in readbacks.iterdir()},{b"unreviewed"})

    def test_wrong_approval_and_changed_job_stop_before_state_or_child(self):
        run=self.prep()
        opts=dict(guard=(self.station,self.audit))
        rc,out,_=self.flow("--approve-app-run","0"*64,**opts)
        self.assertEqual(rc,3,out)
        self.job["station"]["argv"][-1]="fixed"
        self.job["station"]["argv"].append({"input":"payload"})
        self.save_job()
        rc,out,_=self.flow("--approve-app-run",run,**opts)
        self.assertEqual(rc,3,out)
        self.assertIn("job arguments changed",out["error"])
        self.job["station"]["argv"]=self.job["station"]["argv"][:-2]+[{"input":"payload"}]
        self.job["audit"]["before"]=["altered"]
        self.save_job()
        rc,out,_=self.flow("--approve-app-run",run,**opts)
        self.assertEqual(rc,3,out)
        self.assertIn("job readback or required value changed",out["error"])
        self.assertFalse((self.session/"readbacks").exists())

    def test_split_apps_and_silent_stale_state_hold(self):
        self.station.write_text("frozen")
        self.job["station"]["before"]="frozen"
        self.save_job()
        audit_app=self.folder/"auditor.py"
        audit_app.write_text(APP+"\n# separate Python entry-point version\n")
        source=["--station-app",self.app,"--audit-app",audit_app]
        run=self.prep(source=source)
        rc,out,_=self.flow("--approve-app-run",run,source=["--station-app",audit_app,"--audit-app",self.app],
                           guard=(self.station,self.audit))
        self.assertEqual(rc,3,out)
        self.assertIn("local app source differs",out["error"])
        self.assertFalse((self.session/"readbacks").exists())
        rc,out,_=self.flow("--approve-app-run",run,source=source)
        self.assertEqual(rc,2,out)
        self.assertEqual(out["errors"],{"station":[1,2,3]})
        self.assertEqual(out["host_runner"]["kind"],hostapp.SPLIT_KIND)
        self.assertEqual(out["readbacks"]["audit"][-1]["value"],["pocket"]*3)

    def test_held_broker_skips_missing_job_app_state_and_approval(self):
        for mode in (["--prepare"],["--approve-app-run","0"*64]):
            rc,out,_=self.cli("rehearse-shared-app",*mode,"--job",self.folder/"missing-job",
                              "--session",self.session,"--station-state",self.station,"--audit-state",self.audit,
                              "--trusted-app",self.folder/"missing.py",trial="pending",guard=(self.station,self.audit))
            self.assertEqual(rc,2,out)
            self.assertIn("broker",out["errors"])
            self.assertFalse(self.session.exists())

    def test_approved_baseline_changed_stops_even_if_before_value_is_same(self):
        run=self.prep()
        self.station.write_text("initial\n")
        rc,out,_=self.flow("--approve-app-run",run,guard=("",""))
        self.assertEqual(rc,3,out)
        self.assertIn("wrong starting app state",out["error"])
        self.assertFalse((self.session/"readbacks").exists())


    def test_completed_text_results_show_offline_evidence_only(self):
        for planned, starting, wanted in ((0, "initial", "PASS"), (2, "frozen", "HOLD")):
            with self.subTest(outcome=wanted):
                self.session = self.folder / ("session " + wanted)
                self.station.write_text(starting)
                self.job["station"]["before"] = starting
                self.save_job()
                run = self.prep()
                rc,out,err = self.flow("--approve-app-run",run,human=True)
                self.assertEqual(rc,planned,(out,err))
                self.assertIn("Saved receipt pins:",out)
                self.assertIn(str(self.session/"readbacks"),out)
                self.assertIn("check-shared-app",out)
                self.assertIn('session=',out)
                for private in (self.app, self.station, self.audit, self.jobfile):
                    self.assertNotIn(str(private),out)

                # Feed the displayed command the original broker paths.
                # The session with spaces also verifies its shell quoting.
                first = out.index("session=")
                command = out[first:]
                prereq = ['record=' + shlex.quote(str(ROOT/"evidence/checkpoint/source")),
                          'trial=' + shlex.quote(str(ROOT/"evidence/checkpoint/empty"))]
                child = subprocess.run(["/bin/sh","-c","\n".join(prereq+[command])], cwd=ROOT,
                                       stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=20)
                self.assertEqual(child.returncode,planned,child.stderr)

    def test_refused_text_results_do_not_claim_saved_receipts(self):
        rc,out,err = self.flow("--prepare",trial="pending",human=True,guard=(self.station,self.audit))
        self.assertEqual(rc,2,(out,err))
        self.assertFalse(self.session.exists())
        self.assertNotIn("Saved receipt pins",out)
        self.prep()
        rc,out,err = self.flow("--approve-app-run","0"*64,human=True,guard=(self.station,self.audit))
        self.assertEqual(rc,3,(out,err))
        self.assertNotIn("check-shared-app",out+err)
        self.assertFalse((self.session/"receipt-pins.json").exists())


if __name__ == "__main__":
    unittest.main()
