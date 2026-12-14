"""Portable checks for operator-owned stopped lab checkpoints. No SDK or images."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from recovery import shared
from recovery.contract import digest

EVIDENCE=ROOT/"evidence/checkpoint"
SOURCE="adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f"
RUNS={"empty":"2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16","pending":"e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66"}
RESULTS={"empty":"d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf","pending":"120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865"}

def cli(*args):
    return subprocess.run([sys.executable,"-BS",str(ROOT/"rollback.py"),*map(str,args),"--json"],
                          capture_output=True,text=True)


class Checkpoint(unittest.TestCase):
    def setup_args(self, key, **replace):
        args=dict(record=EVIDENCE/"source",receipt=SOURCE,plan="session-journal",
                  trial=EVIDENCE/key,run=RUNS[key],result=RESULTS[key])
        args.update(replace)
        return [word for k,v in args.items() for word in ("--"+k,str(v))]

    def classify(self,key,expected,**replace):
        output=cli("check-shared",*self.setup_args(key,**replace))
        self.assertEqual(output.returncode,expected,(output.stdout,output.stderr))
        answer=json.loads(output.stdout)
        self.assertEqual(answer["status"],expected)
        self.assertFalse(answer["deployment"])
        return answer

    def test_held_stopped_checkpoint_refuses_app_preparation_and_upgrade(self):
        self.classify("pending", 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            commands = [
                ("shared-app-plan", ["--policy", path/"unused", "--out", path/"app"]),
                ("check-shared-app", ["--app-request", path/"unused", "--app-run", "0"*64,
                                      "--station", path/"unused", "--station-receipt", "0"*64,
                                      "--audit", path/"unused", "--audit-receipt", "0"*64]),
            ]
            for cmd, extra in commands:
                with self.subTest(cmd=cmd):
                    result = cli(cmd, *self.setup_args("pending"), *extra)
                    self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                    data = json.loads(result.stdout)
                    self.assertIsNone(data["qualified"])
                    self.assertEqual(set(data["errors"]), {"broker"})
                    self.assertEqual(data["broker"]["owned_checkpoint"]["initial_queues"]["station"], ["folio"])
            self.assertEqual(list(path.iterdir()), [])

    def test_owned_checkpoint_example_needs_only_python_and_checks_both_apps(self):
        example = ROOT/"examples/checkpoint/app-readbacks.py"
        result = subprocess.run([sys.executable, "-BS", str(example)], env=dict(os.environ, PATH=""),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertIn("offline app receipts; no QNX boot or live MQTT", result.stdout)
        self.assertIn("healthy: QUALIFIED IN REHEARSAL exit 0", result.stdout)
        self.assertIn("pending-delivery: HOLD exit 2 | broker refused app preparation", result.stdout)
        self.assertIn('legacy-audit: HOLD exit 2 | effects: {"audit": [2, 3]}', result.stdout)

    def test_owned_app_record_binds_backup_post_replay_and_independent_effect_pair(self):
        data = self.classify("empty", 0)
        root = ROOT/"evidence/checkpoint-app"
        ok, blocked = root/"healthy", root/"legacy-audit"
        run = "4e3507487e08bea667c5f77ea3e48cbcd30476125ae5386c1fd1415e275b7c93"
        station = "0d67b014ce90427832dac21a0556051159cf4b7c036715f8539df754ecdc9778"
        audit = "843773e491b66133639a88403773f8510d6fc92aee470f910cdc291a01644b87"
        wrong_audit = "b01ac539c4ca881bf7c0ff5da947cc2c8cfce06ff721fd46702963b0df064821"

        def verify(request=ok/"request.json", app_run=run, audit_file=ok/"audit.json", audit_pin=audit):
            return cli("check-shared-app", *self.setup_args("empty"), "--app-request", request,
                       "--app-run", app_run, "--station", ok/"station.json", "--station-receipt", station,
                       "--audit", audit_file, "--audit-receipt", audit_pin)
        result = verify()
        self.assertEqual(result.returncode, 0, result.stdout)
        sealed = json.loads(result.stdout)
        self.assertEqual(sealed["broker"]["owned_checkpoint"]["backup_sha256"], data["backup_sha256"])
        self.assertEqual(sealed["broker"]["checkpoint"], data["observations"]["session-journal"]["checkpoint_sha256"])
        self.assertEqual(sealed["broker"]["clients"], {"station":"RackLabel","audit":"Librarian"})
        self.assertEqual(sealed["readbacks"]["audit"][-1]["value"], ["pocket"]*3)
        mixed = verify(audit_file=blocked/"audit.json", audit_pin=wrong_audit)
        self.assertEqual(mixed.returncode, 3, mixed.stdout)
        self.assertIn("different app run", mixed.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"request.json"
            old = json.loads((ok/"request.json").read_bytes())
            for key in ("backup_sha256", "checkpoint", "facts_sha256"):
                with self.subTest(key=key):
                    req = json.loads(json.dumps(old))
                    dst = req["broker"] if key=="checkpoint" else req["broker"]["owned_checkpoint"]
                    dst[key] = "0"*64
                    raw = shared.canonical(req)
                    path.write_bytes(raw)
                    other = verify(request=path, app_run=digest(raw))
                    self.assertEqual(other.returncode, 3, other.stdout)
                    self.assertIn("different broker plan, receipt or checkpoint", other.stdout)

    def test_actual_retained_results_equal_but_queue_changes_the_exact_decision(self):
        n=self.classify("empty",0)
        p=self.classify("pending",2)
        full=p["observations"]["session-journal"]
        self.assertIsNone(p["qualified"])
        self.assertEqual(n["qualified"],"session-journal")
        self.assertEqual(n["journal_sha256"],p["journal_sha256"])
        self.assertEqual(n["observations"]["session-journal"]["retained"],full["retained"])
        self.assertEqual(p["initial_queues"],{"station":["folio"],"audit":[]})
        self.assertEqual(n["initial_queues"],{"station":[],"audit":[]})
        self.assertEqual(full["station"],["folio","pocket","pocket","pocket"])
        self.assertEqual(full["audit"],["pocket","pocket","pocket"])
        self.assertEqual(n["observations"]["session-latest"]["audit"],["pocket"])
        self.assertEqual(n["not_tested"],["journal-new-station"])
        self.assertEqual(p["qualified_alternatives"],[])

    def test_require_original_run_source_plan_and_result(self):
        for difference in (
            {"trial":EVIDENCE/"empty"}, {"run":RUNS["empty"]},
            {"result":RESULTS["empty"]}, {"receipt":"0"*64},
            {"plan":"session-latest"}, {"record":ROOT/"evidence/shared/source"},
        ):
            with self.subTest(difference=difference):
                self.assertIsNone(self.classify("pending",3,**difference)["qualified"])

    def test_unknown_facts_are_not_a_fallback_or_reenrollment(self):
        original=EVIDENCE/"pending"/"request.json"
        for key,value in (
            ("origin","production"),("broker_version","2.1.4"),("broker_sha256","0"*64),
            ("station_id","Librarian"),("audit_id","RackLabel"),("base",True),
            ("station_pending",None),("audit_pending",["folio"]),("topic","library/elsewhere"),
            ("station_pending",["folio"]*16),
        ):
            with self.subTest(key=key,value=value):
                task=json.loads(original.read_bytes())
                task["checkpoint"]["facts"][key]=value
                with self.assertRaises(ValueError):
                    shared.inputs(task,EVIDENCE/"source")
        task=json.loads(original.read_bytes())
        task["station"].update(reconnect="new-clean-allowed",replacement_id="NewRack",old_stays_offline=True)
        with self.assertRaisesRegex(ValueError,"original identities"):
            shared.inputs(task,EVIDENCE/"source")

    def test_read_checks_pin_limit_symlink_and_preserves_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"fixture.db"
            data=b"synthetic path test, not a native database"
            db.write_bytes(data)
            self.assertEqual(shared.read_checkpoint(db,digest(data)),data)
            with self.assertRaisesRegex(ValueError,"approved SHA256"):
                shared.read_checkpoint(db,"a"*64)
            alias=Path(d)/"alias"
            alias.symlink_to(db)
            with self.assertRaises(OSError):
                shared.read_checkpoint(alias,digest(data))
            self.assertEqual(db.read_bytes(),data)
            oversized=Path(d)/"large"
            oversized.write_bytes(data*1000)
            with self.assertRaisesRegex(ValueError,"16384"):
                shared.read_checkpoint(oversized,digest(oversized.read_bytes()))

    def test_transfer_not_in_portable_output_and_native_pin_still_required(self):
        raw=b"owned lab staging payload test"*20
        expected=digest(raw)
        log=["existing observation"]
        q=SimpleNamespace(live=True,offset=1,records=log)
        def native(cmd):
            q.records.append(cmd)
            q.offset+=1
        q.command=native
        def checkpoint(name):
            self.assertEqual(name,"v1.bak")
            self.assertEqual(q.offset,1)
            self.assertEqual(q.records,["existing observation"])
            return expected
        q.checkpoint=checkpoint
        self.assertEqual(shared.stage_checkpoint(q,raw,expected),expected)
        q.live=False
        q.checkpoint=lambda _: "0"*64
        with self.assertRaisesRegex(ValueError,"native checkpoint"):
            shared.stage_checkpoint(q,None,expected)
        for n in ("empty","pending"):
            result=EVIDENCE/n/"result.json"
            self.assertNotIn("base64 -d >v1.bak",result.read_text())
        self.assertFalse(any(x.suffix==".db" for x in EVIDENCE.rglob("*")))

    def test_changed_source_or_mixed_serial_stops_even_if_file_is_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial=Path(tmp)
            shutil.copyfile(EVIDENCE/"empty"/"request.json",trial/"request.json")
            other=json.loads((EVIDENCE/"pending"/"result.json").read_bytes())
            other["run"]=RUNS["empty"]
            (trial/"result.json").write_bytes(shared.canonical(other))
            self.classify("empty",3,trial=trial,result=digest((trial/"result.json").read_bytes()))
            (trial/"result.json").write_bytes(b"")
            self.classify("empty",3,trial=trial)

if __name__=="__main__":
    unittest.main()
