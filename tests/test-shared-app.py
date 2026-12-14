"""Check the optional app interchange and fail-closed use of a real broker HOLD."""
import argparse
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import shared, shared_app
from recovery.contract import digest

SHARED = ROOT/"evidence/shared"
SRC = "f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436"
RUN = "af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb"
RESULT = "09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12"


class SharedApp(unittest.TestCase):
    def setUp(self):
        self.broker = dict(plan="journal-new-station", checkpoint="1"*64, result="2"*64,
                           streams={"station":["C"],"audit":["C","D","C"]}, audit_history=["C","D","C"])
        self.task = dict(schema=shared_app.SCHEMA, nonce="3"*64, broker=self.broker,
                         policy={"station": dict(observer="4"*64, baseline="5"*64, before="ref-A", expected="ref-C"),
                                 "audit": dict(observer="6"*64, baseline="7"*64, before=[])})
        self.run = digest(shared.canonical(self.task))

    def observation(self, role, values, snapshots=None):
        policy = self.task["policy"][role]
        samples = []
        states = snapshots or ([policy["baseline"], "1"*64, "1"*64] if role=="station" else
                               [policy["baseline"],"8"*64,"9"*64,"a"*64,"a"*64])
        for st,val,fp in zip(shared_app.checkpoints(self.task,self.run,role),values,states):
            samples.append(dict(step=st["step"],value=val,snapshot=fp))
        return dict(schema=shared_app.SCHEMA, run=self.run, role=role, observer=policy["observer"], samples=samples)

    def test_matching_independent_readbacks(self):
        s = self.observation("station",["ref-A","ref-C","ref-C"])
        a = self.observation("audit",[[],["C"],["C","D"],["C","D","C"],["C","D","C"]])
        self.assertEqual(shared_app.assess(self.task,self.run,"station",s)[1], [])
        self.assertEqual(shared_app.assess(self.task,self.run,"audit",a)[1], [])
        updates = shared_app.checkpoints(self.task,self.run,"audit")
        self.assertNotEqual(updates[1]["step"],updates[3]["step"])

    def test_complete_wrong_effect_is_not_missing_evidence(self):
        s = self.observation("station",["ref-A","ref-A","ref-A"])
        a = self.observation("audit",[[],["C"],["C","D"],["C","D"],["C","D"]])
        self.assertEqual(shared_app.assess(self.task,self.run,"station",s)[1], [1])
        self.assertEqual(shared_app.assess(self.task,self.run,"audit",a)[1], [3])

    def test_mixed_missing_and_transposed_observations_stop(self):
        a = self.observation("audit",[[],["C"],["C","D"],["C","D","C"],["C","D","C"]])
        for obj in (dict(a, role="station"), dict(a, observer="a"*64), dict(a, run="b"*64),
                    dict(a, samples=a["samples"][:-1]), dict(a,samples=a["samples"][::-1])):
            with self.assertRaises(ValueError):
                shared_app.assess(self.task,self.run,"audit",obj)
        changed = copy.deepcopy(a)
        changed["samples"][-1]["snapshot"]="b"*64
        with self.assertRaises(ValueError):
            shared_app.assess(self.task,self.run,"audit",changed)
        changed = copy.deepcopy(a)
        changed["samples"][0]["snapshot"]="b"*64
        with self.assertRaises(ValueError):
            shared_app.assess(self.task,self.run,"audit",changed)

    def test_saved_state_fingerprint_cannot_claim_contradictory_values(self):
        bad = self.observation("station",["ref-A","ref-C","ref-C"],["5"*64]*3)
        with self.assertRaises(ValueError):
            shared_app.assess(self.task,self.run,"station",bad)

    def test_real_broker_hold_cannot_prepare_or_import_readbacks(self):
        args = ["--record",SHARED/"source","--receipt",SRC,"--trial",SHARED/"trial",
                "--run",RUN,"--result",RESULT,"--plan","session-latest","--json"]
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)
            for cmd,extra in (
                ("shared-app-plan",["--policy",target/"unused","--out",target/"cannot-exist"]),
                ("check-shared-app",["--app-request",target/"unused","--app-run","0"*64,
                                    "--station",target/"unused","--station-receipt","0"*64,
                                    "--audit",target/"unused","--audit-receipt","0"*64]),
            ):
                p = subprocess.run([sys.executable,"-BS",str(ROOT/"rollback.py"),cmd,*map(str,args+extra)],
                                   text=True,capture_output=True)
                self.assertEqual(p.returncode,2,(p.stdout,p.stderr))
                data=json.loads(p.stdout)
                self.assertIsNone(data["qualified"])
                self.assertIn("broker",data["errors"])
            self.assertEqual(list(target.iterdir()),[])

    def test_clean_checkout_sample_needs_only_python(self):
        example = ROOT/"examples/shared/readbacks.py"
        arguments = ((), ("--case", "healthy"), ("--case", "legacy-station"),
                     ("--case", "legacy-audit"))
        for args, status in zip(arguments, (0, 0, 2, 2)):
            with self.subTest(args=args):
                proc = subprocess.run([sys.executable, "-BS", str(example), *args],
                                      env=dict(os.environ, PATH=""), capture_output=True, text=True)
                self.assertEqual(proc.returncode, status, (proc.stdout, proc.stderr))
                self.assertIn("offline, no app or guest started", proc.stdout)
                if not args:
                    self.assertIn('legacy-station: HOLD exit 2 | effects: {"station": [1]}', proc.stdout)
                    self.assertIn('legacy-audit: HOLD exit 2 | effects: {"audit": [3]}', proc.stdout)

    def test_two_independent_pins_and_exact_broker_scope(self):
        data = {"station": self.observation("station",["ref-A","ref-C","ref-C"]),
                "audit": self.observation("audit",[[],["C"],["C","D"],["C","D","C"],["C","D","C"]])}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            req = d/"request.json"
            req.write_bytes(shared.canonical(self.task))
            opt = argparse.Namespace(app_request=req, app_run=self.run, json=True)
            for key, obs in data.items():
                path=d/(key+".json")
                path.write_bytes(shared.canonical(obs))
                setattr(opt,key,path)
                setattr(opt,key+"_receipt",digest(path.read_bytes()))
            with mock.patch.object(shared_app,"context",return_value=(self.broker,{})), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(shared_app.verify(opt),0)
            self.assertEqual(json.loads(out.getvalue())["qualified"],self.broker["plan"])
            with mock.patch.object(shared_app,"context",return_value=(dict(self.broker,checkpoint="b"*64),{})):
                with self.assertRaisesRegex(ValueError,"different broker"):
                    shared_app.verify(opt)
            opt.audit_receipt="c"*64
            with mock.patch.object(shared_app,"context",return_value=(self.broker,{})):
                with self.assertRaisesRegex(ValueError,"saved pin"):
                    shared_app.verify(opt)


if __name__ == "__main__":
    unittest.main()
