"""Returning client checks for two explicitly declared synthetic starting queues."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import gate, imported, returning as r
from recovery.contract import digest, encoded, parse
from recovery.engine import identity
from recovery.guest import field, packet

EX = ROOT/"examples/publisher"
EMPTY = parse((EX/"receipt.empty.json").read_bytes())
PENDING = parse((EX/"receipt.pending-seed.json").read_bytes())
POLICY = parse((EX/"receipt.requirements.json").read_bytes())
SEED = parse((EX/"receipt.publisher.json").read_bytes())["seed"]
TOPIC = PENDING["topic"]
PLAN = "session-latest"
PINS = {
    "empty": "4b4133fbb5743a2769cee2532f91590cd2a13d50d34e67af5d63a25e1a482379",
    "pending-seed": "caf3b850739410758c9d8149980ab5fda1f400caeaf8486addc3e9ea190fb263",
}


def publication(value, mid=2, dup=False):
    return packet(0x3a if dup else 0x32,
                  field(TOPIC.encode()) + mid.to_bytes(2, "big") + value.encode())


def responses(*raw):
    q = Mock()
    q.observations.return_value = {k: SEED.get(k) for k in POLICY["required"]}
    q.loopback.side_effect = raw
    return q


def replies(*values):
    packets = [b"".join(publication(v, i, dup) for i, v in enumerate(values, 2))
               for dup in (False, True)]
    return responses(*(r.RESUMED + p + r.PONG for p in packets), r.RESUMED + r.PONG)


class InitialQueue(unittest.TestCase):
    def test_version_and_condition_are_required_together(self):
        for client in (EMPTY, PENDING):
            r.validate(client, PLAN, POLICY, "deskApp", SEED)
        for bad in (dict(EMPTY, schema="qnx-return/1"), dict(PENDING, queue_at_backup="unknown"),
                    dict(PENDING, semantics="event"), dict(EMPTY, queue_at_backup=False),
                    {k:v for k,v in EMPTY.items() if k != "queue_at_backup"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.validate(bad, PLAN, POLICY, "deskApp", SEED)
        with self.assertRaisesRegex(ValueError, "existing baseline"):
            r.validate(PENDING, PLAN, POLICY, "deskApp", {"desk/lang":"en"})

    def test_one_initial_delivery_counts_against_the_bound(self):
        updates = [(TOPIC, "head-B")]*16
        self.assertEqual(len(r.strategies(EMPTY, updates)["session-journal"]), 16)
        self.assertEqual(len(r.strategies(PENDING, updates[:-1])["session-journal"]), 15)
        with self.assertRaisesRegex(ValueError, "16 deliveries"):
            r.strategies(PENDING, updates)

    def test_queue_condition_changes_repeat_lock(self):
        launch = gate.launch_id("a"*64, "b"*64, PLAN, EMPTY)
        with self.assertRaisesRegex(ValueError, "launch differs"):
            gate.approved(launch + ":" + "e"*64, 0,
                          gate.launch_id("a"*64, "b"*64, PLAN, PENDING), "START")

    def test_probe_reads_the_prior_payload_and_requires_retained_baseline(self):
        self.assertEqual(r.probe(replies("head-A"), PENDING, SEED, POLICY["required"]), ["head-A"])
        self.assertEqual(r.probe(responses(r.RESUMED+r.PONG, r.RESUMED+r.PONG),
                                 EMPTY, SEED, POLICY["required"]), [])
        q = replies("head-A")
        q.observations.return_value[TOPIC] = "other"
        with self.assertRaisesRegex(ValueError, "retained state"):
            r.probe(q, PENDING, SEED, POLICY["required"])

    def test_missing_extra_wrong_or_ambiguous_initial_evidence_is_not_a_decision(self):
        for client,q in ((PENDING, responses(r.RESUMED+r.PONG)), (EMPTY, replies("head-A")),
                         (PENDING, replies("head-B")), (PENDING, replies("head-A", "head-A")),
                         (PENDING, responses(r.NEW+r.PONG)), (EMPTY, responses(r.NEW+r.PONG)),
                         (PENDING, responses(r.RESUMED+publication("head-A")))):
            with self.subTest(client=client), self.assertRaises(ValueError):
                r.probe(q, client, SEED, POLICY["required"])

    def test_no_silent_discard_or_reordering_after_restore(self):
        writes = [(TOPIC, "head-C")]
        for vals in (("head-C",), ("head-C","head-A"), ("head-A","head-A","head-C")):
            with self.subTest(values=vals), self.assertRaises(ValueError):
                r.observe(replies(*vals), PENDING, writes, ["head-A"])

    def test_verdict_depends_on_first_value_not_queue_length(self):
        writes = [(TOPIC, "head-C")]
        for value,expected in [("head-A","wrong first setting"), ("head-C",None)]:
            resumed,delivered = r.observe(replies(value,"head-C"), PENDING, writes, [value])
            self.assertEqual(r.assess(PENDING, resumed, delivered), expected)


class NativeReceipts(unittest.TestCase):
    def check(self, mode, status, record=None, receipt=None):
        path = record or ROOT/"evidence/return"/mode
        proc = subprocess.run([sys.executable,"-BS",str(ROOT/"rollback.py"),"check-gate",
                               "--record",str(path),"--receipt",receipt or PINS[mode],
                               "--plan",PLAN,"--json"], capture_output=True)
        self.assertEqual(proc.returncode, status, proc.stdout or proc.stderr)
        result = json.loads(proc.stdout)
        self.assertFalse(result["deployment"])
        return result

    def test_same_retained_state_and_journal_different_decision(self):
        empty = self.check("empty", 0)
        pending = self.check("pending-seed", 2)
        self.assertEqual(empty["contract"], pending["contract"])
        self.assertEqual(empty["qualified"], PLAN)
        self.assertIsNone(pending["qualified"])
        for result,prefix in [(empty,[]), (pending,["head-A"])]:
            rows = result["observations"]
            probe = rows[PLAN]["backup_probe"]
            self.assertTrue(probe["retained_verified"])
            self.assertEqual(probe["queued"], prefix)
            self.assertEqual(len({probe["pid"],*[row["restarted_pid"] for row in rows.values()]}), 4)
            for plan,row in rows.items():
                self.assertEqual((row["met"],row["total"]), (4,4))
                self.assertEqual(row["backup_probe"], probe)
                if plan == "logical-latest":
                    self.assertIsNone(row["baseline_sha256"])
                    self.assertFalse(row["returning"]["session_present"])
                else:
                    self.assertEqual(row["baseline_sha256"], probe["backup_sha256"])
                    self.assertTrue(row["returning"]["session_present"])
                    after = ["head-C"] if plan==PLAN else ["head-B","head-C"]
                    self.assertEqual(row["returning"]["delivered"],prefix+after)
            if prefix:
                self.assertTrue(all(row["errors"] for row in rows.values()))
        self.assertNotEqual(empty["observations"][PLAN]["baseline_sha256"],
                            pending["observations"][PLAN]["baseline_sha256"])

    def test_wrong_receipt_cannot_turn_pending_into_empty(self):
        self.check("pending-seed",3,receipt=PINS["empty"])

    def test_replay_demands_probe_and_clone_even_with_new_outer_digests(self):
        origin=ROOT/"evidence/return/pending-seed"
        for step in (b"mv state.db probed.db",b"cp v1.bak state.db"):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp)/"record"
                shutil.copytree(origin,copy)
                trial = copy/"trial"
                serial = trial/"serial.jsonl"
                lines = serial.read_bytes().splitlines(keepends=True)
                del lines[next(i for i,v in enumerate(lines) if step in v)]
                serial.write_bytes(b"".join(lines))
                envelope = parse((copy/"gate.json").read_bytes())
                envelope["trial"] = identity({name:(trial/name).read_bytes() for name in imported.FILES})
                record = encoded(envelope)+b"\n"
                (copy/"gate.json").write_bytes(record)
                self.assertIn("QNX command", self.check("pending-seed",3,copy,digest(record))["error"])


if __name__ == "__main__":
    unittest.main()
