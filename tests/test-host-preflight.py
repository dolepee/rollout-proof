"""CLI contract tests with invented data; not eKuiper execution evidence."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import host_preflight as h


class HostPreflight(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.probe = h.canonical([dict(seq=i, kind="probe", route="no-update") for i in (31, 32)])
        self.spec = dict(schema=h.APPROVAL, profile=h.PROFILE, capture_policy_sha256="1"*64, configuration_sha256="2"*64,
                         probe_sha256=h.sha(self.probe), expected_saved_active="synthetic-17",
                         rule_metadata={"rule_sha256":"6"*64,"stream_sha256":"7"*64})
        self.spec["rollback_build"] = dict(product="eKuiper", version="2.4.5", archive_sha256="8"*64,
                                          executable_sha256="9"*64)
        self.spec["writer_build"] = dict(product="eKuiper", version="2.5.0-alpha.5", archive_sha256="a"*64,
                                        executable_sha256="b"*64)
        self.spec["checkpoints"] = {}
        for i,(case,mode) in enumerate((("reference",h.LEGACY_MAP),("rewritten",h.ENVELOPE)),1):
            self.spec["checkpoints"][case] = dict(encoding=mode,latest_key=101+i,latest_row_sha256=str(i+3)*64,
                capture_approval_sha256=str(i+5)*64,capture_observation_sha256=str(i+7)*64,
                files={name:h.sha((str(i)+name).encode()) for name in h.STATE_FILES.split()})
        self.reference = self.record("reference")
        self.rewritten = self.record("rewritten")
        self.rewritten.update(decode_error=h.REFUSAL,probe_outputs=[])

    def record(self, case):
        chosen = self.spec["checkpoints"][case]
        return dict(schema=h.OBSERVATION,profile=h.PROFILE,capture_policy_sha256=self.spec["capture_policy_sha256"],
                    rollback_build=self.spec["rollback_build"],probe_sha256=self.spec["probe_sha256"],
                    configuration_sha256=self.spec["configuration_sha256"],saved_checkpoint=chosen,
                    preserved_files=chosen["files"],rule_metadata=self.spec["rule_metadata"],
                    closed=True,normally_started=True,decode_error=None,
                    probe_outputs=h.contract(self.spec,self.probe))

    def cli(self, *, expected, case="rewritten", spec=None, reference=None, candidate=None, changes=None,
            guard=False, no_json=False, omit=None):
        files = {"approval":h.canonical(self.spec if spec is None else spec),
                 "probe":self.probe,"reference":h.canonical(self.reference if reference is None else reference),
                 "observation":h.canonical(self.rewritten if candidate is None else candidate)}
        pins = {}
        args = []
        for n,d in files.items():
            f = self.path/n
            if omit != n:
                f.write_bytes(d)
            pins[n] = h.sha(d)
            args.extend(("--"+n,str(f)))
        pins.update(changes or {})
        for n in ("approval","reference","observation"):
            args.extend(("--"+n+"-pin",pins[n]))
        front = [sys.executable,"-BS"]
        if guard:
            front += ["-c", r"""
import runpy, sys, os
def audit(event,args):
    if event.startswith(("subprocess.","socket.","os.exec","os.posix_spawn","sqlite3.connect")):
        raise AssertionError("unexpected runtime process, network or app DB use")
sys.addaudithook(audit)
sys.argv=sys.argv[1:]
sys.path.insert(0,os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0],run_name="__main__")
"""]
        r = subprocess.run(front+[str(ROOT/"rollback.py"),"check-host-preflight","--case",case,*args,
                                 *([] if no_json else ["--json"])],
                           capture_output=True,text=True,timeout=20)
        self.assertEqual(r.returncode,expected,(r.stdout,r.stderr))
        if no_json:
            return r.stdout
        doc = json.loads(r.stdout)
        self.assertEqual(doc["status"],expected)
        self.assertFalse(doc["deployment"])
        self.assertFalse(doc["qnx_verified"])
        return doc

    def test_original_can_only_proceed_to_an_independent_rehearsal(self):
        q = self.cli(expected=0,case="reference",candidate=self.reference,guard=True)
        self.assertEqual(q["decision"],"PROCEED_TO_REHEARSAL")
        self.assertEqual(q["observed"]["rows"], q["expected"])
        t = self.cli(expected=0,case="reference",candidate=self.reference,no_json=True)
        self.assertIn("not a QNX or deployment qualification",t)
        self.assertNotIn("QUALIFIED",t)

    def test_explicit_ordinary_decode_failure_and_independent_envelope_witness_block(self):
        q = self.cli(expected=2,guard=True)
        self.assertEqual(q["decision"],"BLOCK")
        self.assertEqual(q["observed"]["rows"],[])
        self.assertEqual(q["observed"]["encoding"],h.ENVELOPE)
        self.assertEqual(q["observed"]["decode_error"],h.REFUSAL)
        self.assertEqual([x["active"] for x in q["baseline"]["rows"]],["synthetic-17"]*2)

    def test_normal_start_and_silence_do_not_prove_a_block_or_pass(self):
        q = self.cli(expected=3,candidate=dict(self.rewritten,decode_error=None))
        self.assertEqual(q["decision"],"UNKNOWN")
        self.assertIn("silence",q["reason"])
        q = self.cli(expected=3,candidate=dict(self.rewritten,closed=False))
        self.assertIn("incomplete",q["reason"])

    def test_wrong_or_missing_approval_configuration_and_observations_never_pass(self):
        for name in ("approval","reference","observation"):
            with self.subTest(name=name):
                q = self.cli(expected=3,changes={name:"f"*64})
                self.assertIn("saved pin",q["reason"])
        q = self.cli(expected=3,candidate=dict(self.rewritten,configuration_sha256="f"*64))
        self.assertIn("prelaunch configuration",q["reason"])
        missing = dict(self.rewritten)
        del missing["configuration_sha256"]
        self.assertEqual(self.cli(expected=3,candidate=missing)["decision"],"UNKNOWN")

    def test_cross_backup_cross_run_or_modification_never_pass(self):
        q = self.cli(expected=3,candidate=self.reference)
        self.assertIn("different or changed stopped",q["reason"])
        other = dict(self.rewritten,capture_policy_sha256="f"*64)
        q = self.cli(expected=3,candidate=other)
        self.assertIn("different original capture policy",q["reason"])
        other = copy.deepcopy(self.rewritten)
        other["saved_checkpoint"]["capture_approval_sha256"] = self.reference["saved_checkpoint"]["capture_approval_sha256"]
        self.assertIn("different or changed stopped",self.cli(expected=3,candidate=other)["reason"])
        with self.subTest("original changed"):
            other = copy.deepcopy(self.rewritten)
            other["preserved_files"]["checkpoint.db"] = "f"*64
            self.assertEqual(self.cli(expected=3,candidate=other)["decision"],"UNKNOWN")
        with self.subTest("rule changed"):
            other = copy.deepcopy(self.rewritten)
            other["rule_metadata"]["rule_sha256"] = "f"*64
            self.assertIn("persisted rule",self.cli(expected=3,candidate=other)["reason"])

    def test_complete_wrong_order_repeat_and_saved_route_block(self):
        for rows in (self.reference["probe_outputs"][::-1],
                     self.reference["probe_outputs"]+[self.reference["probe_outputs"][1]],
                     [dict(x,active="wrong") for x in self.reference["probe_outputs"]]):
            with self.subTest(rows=rows):
                observed = dict(self.rewritten,decode_error=None,probe_outputs=rows)
                self.assertEqual(self.cli(expected=2,candidate=observed)["decision"],"BLOCK")

    def test_observed_extra_probe_cannot_override_a_bad_reference(self):
        wrong = dict(self.reference,probe_outputs=self.reference["probe_outputs"][::-1])
        q = self.cli(expected=3,reference=wrong,candidate=self.record("rewritten"))
        self.assertIn("control did not",q["reason"])

    def test_decoder_text_alone_and_unknown_artifact_do_not_qualify(self):
        q = self.cli(expected=3,case="reference",candidate=dict(self.reference,probe_outputs=[],decode_error=h.REFUSAL))
        self.assertIn("contradictory checkpoint",q["reason"])
        q = self.cli(expected=3,omit="observation")
        self.assertEqual(q["decision"],"UNKNOWN")


if __name__ == "__main__":
    unittest.main()
