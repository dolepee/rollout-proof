"""Known audit backlog checks. Wire-unit fixtures here do not simulate a QNX boot."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import guest, returning, shared, shared_app
from recovery.contract import digest

EVIDENCE = ROOT/"evidence/checkpoint"
TOKENS = ["prior-a", "prior-b"]


class Backlog(unittest.TestCase):
    def setUp(self):
        self.record = EVIDENCE/"source"
        self.old = json.loads((EVIDENCE/"empty/request.json").read_bytes())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.checkpoint = self.root/"checkpoint"
        self.checkpoint.write_bytes(b"opaque host-only test bytes")
        self.sha = digest(self.checkpoint.read_bytes())
        self.facts = copy.deepcopy(self.old["checkpoint"]["facts"])
        self.facts.update(audit_pending=TOKENS)
        self.prefix = dict(schema=shared.PREFIX_SCHEMA, checkpoint_sha256=self.sha,
                           station_id=self.facts["station_id"], audit_id=self.facts["audit_id"],
                           history=TOKENS, **{k:self.facts[k] for k in shared.SCOPE})
        self.files = {n: self.root/n for n in ("station", "audit", "checkpoint-facts", "audit-prefix")}
        for name, obj in (("station",self.old["station"]),("audit",self.old["audit"]),
                          ("checkpoint-facts",self.facts),("audit-prefix",self.prefix)):
            self.files[name].write_bytes(shared.canonical(obj))

    def cli_prepare(self, *extra):
        return subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), "shared-plan",
                               "--record", str(self.record), "--receipt", self.old["source"],
                               "--checkpoint", str(self.checkpoint), "--checkpoint-pin", self.sha,
                               "--out", str(self.root/"trial"), "--plan", "session-journal", "--json",
                               *[word for n in ("station","audit","checkpoint-facts")
                                 for word in ("--"+n,str(self.files[n]))], *map(str,extra)],
                              capture_output=True, text=True, timeout=20)

    def task(self):
        return dict(self.old, schema=shared.BACKLOG_SCHEMA, checkpoint=dict(sha256=self.sha,facts=self.facts),
                    audit_prefix=dict(sha256=digest(shared.canonical(self.prefix)),record=self.prefix))

    def test_existing_mode_does_not_silently_accept_a_declared_backlog(self):
        result = self.cli_prepare()
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn("pre-window auditor messages are unsupported", result.stdout)
        self.assertFalse((self.root/"trial").exists())

    def test_pinned_ordered_prefix_prepares_new_mode_without_starting_a_guest(self):
        r = self.cli_prepare("--audit-prefix",self.files["audit-prefix"],
                             "--audit-prefix-pin",digest(shared.canonical(self.prefix)))
        self.assertEqual(r.returncode, 0, r.stdout)
        prepared = json.loads(r.stdout)
        self.assertEqual(prepared["request"]["schema"], shared.BACKLOG_SCHEMA)
        self.assertEqual(prepared["request"]["audit_prefix"], self.task()["audit_prefix"])
        source = shared.inputs(prepared["request"], self.record)
        self.assertEqual(source.initial, [[], TOKENS])
        self.assertEqual(source.expected_audit, TOKENS + self.old["audit"]["history"])
        self.assertEqual(list((self.root/"trial").iterdir()), [self.root/"trial/request.json"])

    def test_no_request_without_both_approval_inputs_or_with_wrong_pin(self):
        for args in (("--audit-prefix",self.files["audit-prefix"]),
                     ("--audit-prefix-pin","0"*64),
                     ("--audit-prefix",self.files["audit-prefix"],"--audit-prefix-pin","0"*64)):
            with self.subTest(args=args):
                r = self.cli_prepare(*args)
                self.assertEqual(r.returncode, 3, r.stdout)
                self.assertFalse((self.root/"trial").exists())

    def test_wrong_order_identity_backup_scope_or_unknown_prefix_stops(self):
        for patch in (dict(history=TOKENS[::-1]), dict(history=[]), dict(history=None),
                      dict(history=TOKENS*8), dict(station_id=self.facts["audit_id"]),
                      dict(audit_id="separate"), dict(checkpoint_sha256="0"*64),
                      dict(base=self.facts["base"]-1), dict(topic="uncorrelated/topic")):
            with self.subTest(patch=patch):
                t = self.task()
                v = dict(self.prefix, **patch)
                t["audit_prefix"] = dict(sha256=digest(shared.canonical(v)), record=v)
                with self.assertRaises(ValueError):
                    shared.inputs(t,self.record)
        t = self.task()
        t["audit_prefix"] = None
        with self.assertRaisesRegex(ValueError,"independently approved prefix"):
            shared.inputs(t,self.record)

    def test_station_queue_is_empty_and_both_original_ids_are_required(self):
        for slot in ("station_queue", "replacement"):
            with self.subTest(slot=slot):
                t = copy.deepcopy(self.task())
                if slot == "station_queue":
                    t["checkpoint"]["facts"]["station_pending"] = ["prior-a"]
                else:
                    t["station"].update(reconnect="new-clean-allowed", replacement_id="NewOne",
                                        old_stays_offline=True)
                with self.assertRaises(ValueError):
                    shared.inputs(t,self.record)

    def test_probe_refuses_partial_or_different_order_before_recovery(self):
        task = self.task()
        src = shared.inputs(task,self.record)
        client = {k:task[k] for k in ("station","audit")}
        q = SimpleNamespace(observations=lambda spec:spec["required"])
        def publish(v,i):
            return guest.packet(0x32,guest.field(src.topic.encode())+i.to_bytes(2,"big")+v.encode())
        with mock.patch.object(returning,"exchange",side_effect=[
                returning.RESUMED, returning.RESUMED+publish(TOKENS[1],1)+publish(TOKENS[0],2)]), \
                mock.patch.object(returning,"settle") as settled:
            with self.assertRaisesRegex(ValueError,"checkpoint queue differs"):
                shared.probe_checkpoint(q,src,list(client.values()))
            self.assertEqual(settled.call_count,1)  # only the independently verified empty station

    def test_protocol_retries_are_not_extra_but_an_extra_logical_publish_holds(self):
        task = self.task()
        src = shared.inputs(task,self.record)
        for extra in ([], [src.expected_audit[-1]]):
            sequence = src.expected_audit + extra
            with self.subTest(extra=extra):
                def frames(flag):
                    return b"".join(guest.packet(flag,guest.field(src.topic.encode())+
                                    n.to_bytes(2,"big")+m.encode()) for n,m in enumerate(sequence,1))
                with mock.patch.object(returning,"exchange",side_effect=[returning.RESUMED+frames(0x32),
                        returning.RESUMED+frames(0x3a), returning.RESUMED]):
                    active, delivered = shared.observe_backlogged_audit(object(),task["audit"])
                self.assertTrue(active)
                self.assertEqual(delivered,sequence)
                row = shared.observed_row(task["station"],task["audit"],src,src.desired["required"],
                                          [task["station"]["current"]],delivered,True,True)
                self.assertEqual(bool(row["errors"].get("audit")),bool(extra))
        with mock.patch.object(returning,"exchange",return_value=returning.RESUMED):
            with self.assertRaisesRegex(ValueError,"no witnessed audit"):
                shared.observe_backlogged_audit(object(),task["audit"])

    def test_app_binds_prefix_and_rejects_lost_saved_entry(self):
        task = self.task()
        src = shared.inputs(task,self.record)
        c = task["station"]["current"]
        row = shared.observed_row(task["station"],task["audit"],src,src.desired["required"],[c],
                                  src.expected_audit,True,True)
        row["checkpoint_sha256"] = "9"*64
        facts = dict(backup_sha256=self.sha,initial_queues={"station":[],"audit":TOKENS},
                     observations={task["plan"]:row})
        with mock.patch.object(shared,"evidence",return_value=(task,src,facts)):
            broker, errors = shared_app.context(SimpleNamespace(run="a"*64,result="b"*64))
        self.assertEqual(errors,{})
        self.assertEqual(broker["audit_history"],src.expected_audit)
        self.assertEqual(broker["owned_checkpoint"]["audit_prefix_sha256"],task["audit_prefix"]["sha256"])
        before = ["saved-before-backup"]
        policy = dict(station=dict(observer="c"*64, baseline="d"*64,before="prior",expected=c),
                      audit=dict(observer="e"*64,baseline="f"*64,before=before))
        prep = shared_app.preparation(broker,policy)
        for drop in (None,1,len(src.expected_audit)):
            with self.subTest(drop=drop):
                latest = before
                snap = policy["audit"]["baseline"]
                samples = []
                for i,step in enumerate(prep["steps"]["audit"]):
                    if step["stage"] == "commit" and i != drop:
                        latest = latest + [step["payload"]]
                        snap = digest(shared.canonical(latest))
                    samples.append(dict(step=step["step"],snapshot=snap,value=latest))
                obs = dict(schema=shared_app.SCHEMA,run=prep["app_run"],role="audit",
                           observer=policy["audit"]["observer"],samples=samples)
                _, mismatches = shared_app.assess(prep["request"],prep["app_run"],"audit",obs)
                self.assertEqual(mismatches[0] if mismatches else None,drop)


if __name__=="__main__":
    unittest.main()
