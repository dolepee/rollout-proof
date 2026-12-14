"""Owned dual-queue admission and binding. These unit fixtures do not boot QNX."""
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

SOURCE = ROOT / "evidence/checkpoint/source"
OLD = ROOT / "evidence/checkpoint/empty/request.json"


def approval(obj):
    return dict(sha256=digest(shared.canonical(obj)), record=obj)


class DualPending(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.raw = self.root / "opaque-test-checkpoint"
        self.raw.write_bytes(b"Host-only fixture; never boot this test input.")
        self.pin = digest(self.raw.read_bytes())
        old = json.loads(OLD.read_bytes())
        self.station = dict(old["station"], reconnect="new-clean-allowed",
                            replacement_id="NewLabStation", old_stays_offline=True)
        self.audit = old["audit"]
        self.scope = {k: self.station[k] for k in shared.SCOPE}
        self.facts = dict(old["checkpoint"]["facts"], station_pending=["previous-route"],
                          audit_pending=["previous-ticket", "previous-route"])
        self.prefix = dict(**self.scope, schema=shared.PREFIX_SCHEMA,
                           checkpoint_sha256=self.pin, station_id=self.station["client_id"],
                           audit_id=self.audit["client_id"], history=self.facts["audit_pending"])
        self.permit = dict(**self.scope, schema=shared.REPLACEMENT_APPROVAL_SCHEMA,
                           source_sha256=old["source"], checkpoint_sha256=self.pin,
                           facts_sha256=digest(shared.canonical(self.facts)),
                           audit_prefix_sha256=approval(self.prefix)["sha256"],
                           station_id=self.station["client_id"], audit_id=self.audit["client_id"],
                           replacement_id=self.station["replacement_id"], old_stays_offline=True)
        self.task = dict(old, schema=shared.DUAL_SCHEMA, plan=shared.REPLACEMENT,
                         station=self.station, checkpoint=dict(sha256=self.pin, facts=self.facts),
                         audit_prefix=approval(self.prefix), replacement_approval=approval(self.permit))
        self.paths = {key: self.root / (key + ".json") for key in
                      ("station", "audit", "checkpoint-facts", "audit-prefix", "replacement-approval")}
        self.write_policies()

    def write_policies(self):
        for key, value in zip(self.paths, (self.station, self.audit, self.facts, self.prefix, self.permit)):
            self.paths[key].write_bytes(shared.canonical(value))

    def prepare(self, *more, plan=shared.REPLACEMENT, out="trial"):
        args = [str(ROOT/"rollback.py"), "shared-plan", "--record", str(SOURCE),
                "--receipt", self.task["source"], "--plan", plan, "--out", str(self.root/out),
                "--checkpoint", str(self.raw), "--checkpoint-pin", self.pin, "--json"]
        for key in ("station", "audit", "checkpoint-facts", "audit-prefix"):
            args += ["--"+key, str(self.paths[key])]
        args += ["--audit-prefix-pin", approval(self.prefix)["sha256"], *map(str, more)]
        return subprocess.run([sys.executable, "-BS", *args], capture_output=True, text=True, timeout=15)

    def flags(self, pin=None):
        return ("--dual-pending", "--replacement-approval", self.paths["replacement-approval"],
                "--replacement-approval-pin", pin or approval(self.permit)["sha256"])

    def test_actual_cli_requires_explicit_opt_in_and_independent_permission(self):
        for flag in ((), ("--dual-pending",), self.flags("0"*64),
                     ("--dual-pending", "--replacement-approval", self.paths["replacement-approval"]),
                     self.flags()[1:]):
            with self.subTest(flag=flag):
                result = self.prepare(*flag)
                self.assertEqual(result.returncode, 3, result.stdout)
                self.assertFalse((self.root/"trial").exists())
        result = self.prepare(*self.flags())
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        obj = json.loads(result.stdout)
        self.assertEqual(obj["request"]["schema"], shared.DUAL_SCHEMA)
        self.assertEqual(obj["request"]["replacement_approval"], self.task["replacement_approval"])
        self.assertEqual(list((self.root/"trial").iterdir()), [self.root/"trial/request.json"])
        context = shared.inputs(obj["request"], SOURCE)
        self.assertEqual(context.initial, [self.facts["station_pending"], self.facts["audit_pending"]])
        self.assertEqual(context.expected_audit, self.prefix["history"]+self.audit["history"])

    def test_resume_policy_never_schedules_or_accepts_the_replacement(self):
        self.station.update(reconnect="resume-required", replacement_id=None, old_stays_offline=False)
        self.paths["station"].write_bytes(shared.canonical(self.station))
        denied = self.prepare("--dual-pending")
        self.assertEqual(denied.returncode, 3, denied.stdout)
        self.assertFalse((self.root/"trial").exists())
        mixed = self.prepare(*self.flags(), plan="session-journal")
        self.assertEqual(mixed.returncode, 3, mixed.stdout)
        self.assertFalse((self.root/"trial").exists())
        resumed = self.prepare("--dual-pending", plan="session-journal")
        self.assertEqual(resumed.returncode, 0, resumed.stdout)
        req = json.loads(resumed.stdout)["request"]
        self.assertEqual(req["plan"], "session-journal")
        self.assertIsNone(req["replacement_approval"])
        self.assertFalse(shared.inputs(req, SOURCE).replace)

    def test_valid_hash_cannot_reassign_the_replacement_to_a_different_scope(self):
        for patch in (dict(source_sha256="0"*64), dict(checkpoint_sha256="0"*64),
                      dict(facts_sha256="0"*64), dict(audit_prefix_sha256="0"*64),
                      dict(old_stays_offline=1), dict(station_id="OtherStation"), dict(audit_id="OtherAudit"),
                      dict(replacement_id="OtherReplacement"), dict(base=True), dict(topic="other/topic")):
            with self.subTest(patch=patch):
                mixed = dict(self.task, replacement_approval=approval(dict(self.permit, **patch)))
                with self.assertRaisesRegex(ValueError, "replacement permission must bind"):
                    shared.inputs(mixed, SOURCE)

    def test_empty_or_unknown_queues_do_not_enter_dual_mode(self):
        for patch in (dict(station_pending=[]), dict(station_pending=None), dict(audit_pending=[]),
                      dict(station_pending=["s"]*16), dict(audit_pending=["unapproved"])):
            with self.subTest(patch=patch):
                t = copy.deepcopy(self.task)
                t["checkpoint"]["facts"].update(patch)
                with self.assertRaises(ValueError):
                    shared.inputs(t, SOURCE)

    def test_legacy_owned_backlog_and_replacement_guard_are_unchanged(self):
        old_style = dict(self.task, schema=shared.BACKLOG_SCHEMA)
        del old_style["replacement_approval"]
        with self.assertRaisesRegex(ValueError,"replacement is unsupported"):
            shared.inputs(old_style, SOURCE)
        old_style["plan"] = "session-journal"
        old_style["station"] = dict(self.station,reconnect="resume-required",replacement_id=None,old_stays_offline=False)
        with self.assertRaisesRegex(ValueError, "empty starting station queue"):
            shared.inputs(old_style,SOURCE)

    def test_absence_is_observed_without_clearing_existing_client_state(self):
        cid = "NewLabStation"
        for response in (returning.RESUMED, returning.RESUMED+b"more", returning.NEW+b"more", b""):
            with self.subTest(response=response), mock.patch.object(returning,"exchange",return_value=response) as exchange:
                with self.assertRaisesRegex(ValueError,"replacement identity.*absence is unproven"):
                    shared.prove_unused_replacement(object(),cid)
                self.assertEqual(exchange.call_args.args[1], returning.connect({"client_id":cid}))
                body,tail = guest.unpack(exchange.call_args.args[1],0x10)
                self.assertFalse(tail)
                self.assertEqual(body[7],0)  # MQTT 3.1.1 CONNECT flags, no clean-session bit
        with mock.patch.object(returning,"exchange",return_value=returning.NEW) as exchange:
            shared.prove_unused_replacement(object(),cid)
            self.assertEqual(exchange.call_count,1)

    def app_context(self):
        src = shared.inputs(self.task,SOURCE)
        row = dict(station=[self.station["current"]], audit=src.expected_audit, station_resumed=False,
                   audit_resumed=True, errors={}, checkpoint_sha256="1"*64, replacement_id_unused=True,
                   replacement_probe_checkpoint_sha256="1"*64, stopped_replacement_sha256="2"*64,
                   old_station_pending=self.facts["station_pending"]+self.audit["history"])
        facts = dict(backup_sha256=self.pin, initial_queues=dict(station=self.facts["station_pending"],
                     audit=self.facts["audit_pending"]), observations={shared.REPLACEMENT:row})
        return src,row,facts

    def test_app_binds_exact_replacement_id_prefix_and_untouched_parked_evidence(self):
        src,row,facts = self.app_context()
        with mock.patch.object(shared,"evidence", return_value=(self.task,src,facts)):
            broker,errs=shared_app.context(SimpleNamespace(run="a"*64,result="b"*64))
        self.assertEqual(errs,{})
        self.assertEqual(broker["clients"],dict(station=self.station["replacement_id"],audit=self.audit["client_id"]))
        owned=broker["owned_checkpoint"]
        self.assertEqual(owned["audit_prefix_sha256"],self.task["audit_prefix"]["sha256"])
        self.assertEqual(owned["replacement"],dict(approval_sha256=self.task["replacement_approval"]["sha256"],
                         original_id=self.station["client_id"],new_id=self.station["replacement_id"],unused_on_checkpoint="1"*64,
                         parked_queue=row["old_station_pending"],preserved_sha256="2"*64))
        self.assertEqual(broker["audit_history"],src.expected_audit)

    def test_app_cannot_qualify_a_mixed_or_missing_parked_witness(self):
        src,original,facts = self.app_context()
        for patch in (dict(replacement_id_unused=False), dict(replacement_probe_checkpoint_sha256="7"*64),
                      dict(stopped_replacement_sha256="unknown"), dict(old_station_pending=[]),
                      dict(station_resumed=True),dict(audit_resumed=False)):
            with self.subTest(patch=patch), mock.patch.object(shared,"evidence",return_value=(self.task,src,
                        dict(facts,observations={shared.REPLACEMENT:dict(original,**patch)}))):
                with self.assertRaises(ValueError):
                    shared_app.context(SimpleNamespace(run="a"*64,result="b"*64))


if __name__ == "__main__":
    unittest.main()
