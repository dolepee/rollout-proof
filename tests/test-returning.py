"""Checks for the optional durable subscriber contract. No guest required."""
import base64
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
from recovery import gate, returning as r
from recovery.contract import digest, encoded, parse
from recovery.guest import field, packet

EX = ROOT/"examples/publisher"
CLIENT = parse((EX/"receipt.returning.json").read_bytes())
POLICY = parse((EX/"receipt.requirements.json").read_bytes())
TOPIC = CLIENT["topic"]
EVENTS = [(TOPIC, "head-B"), ("other", None), ("other", "v"), (TOPIC, "head-C")]
FULL = "session-journal"
LAST = "session-latest"
LOST = "logical-latest"
RECORD = ROOT/"evidence/return/receipt"
PIN = "08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec"


def delivery(value, ident=12, topic=TOPIC, flags=0x32):
    return packet(flags, field(topic.encode()) + ident.to_bytes(2, "big") + value.encode())


def guest(*responses):
    q = Mock()
    q.loopback.side_effect = responses
    return q


class Subscriber(unittest.TestCase):
    def test_policy_not_inferred(self):
        for bad in (None, dict(CLIENT, first="head-B"), dict(CLIENT, topic="station/banner", first=None),
                    dict(CLIENT, semantics="command"), dict(CLIENT, semantics="event"), dict(CLIENT, base=True),
                    dict(CLIENT, tip=901), dict(CLIENT, client_id="deskApp"), dict(CLIENT, client_id="bad id"),
                    dict(CLIENT, release="ancient"), dict(CLIENT, extra=1), dict(CLIENT, topic="other")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.validate(bad, FULL, POLICY, "deskApp")
        with self.assertRaises(ValueError):
            r.validate(CLIENT, "backup-journal", POLICY, "deskApp")
        r.validate(CLIENT, FULL, POLICY, "deskApp")

    def test_compaction_is_permitted_only_on_one_named_setting(self):
        plans = r.strategies(CLIENT, EVENTS)
        self.assertEqual(plans[FULL], EVENTS)
        self.assertEqual(plans[LAST], EVENTS[1:])
        self.assertEqual(plans[LOST], EVENTS[1:])
        for bad in ([("other", "setting")], [(TOPIC, None)] + EVENTS):
            with self.assertRaises(ValueError):
                r.strategies(CLIENT, bad)

    def test_same_id_no_accidental_resubscription_and_actual_puback(self):
        good = "head-C"
        q = guest(r.RESUMED + delivery(good) + r.PONG,
                  r.RESUMED + delivery(good, flags=0x3a) + r.PONG, r.RESUMED + r.PONG)
        self.assertEqual(r.observe(q, CLIENT, EVENTS[1:]), (True, [good]))
        sent = [base64.b64decode(call.args[0]) for call in q.loopback.call_args_list]
        hello = packet(0x10, field(b"MQTT") + b"\4\0\0\x3c" + field(b"ReceiptWorker"))
        self.assertEqual(sent, [hello + r.PING, hello + b"\x40\x02\0\x0c" + r.PING, hello + r.PING])

    def test_new_session_is_observed_failure_not_inferred_from_silence(self):
        self.assertEqual(r.observe(guest(r.NEW + r.PONG), CLIENT, EVENTS), (False, []))
        self.assertIn("session lost", r.assess(CLIENT, False, []))
        with self.assertRaisesRegex(ValueError, "no setting"):
            r.observe(guest(r.RESUMED + r.PONG), CLIENT, EVENTS)

    def test_stop_on_truncated_duplicate_unknown_or_ambiguous_data(self):
        msg = delivery("head-C")
        for packet_bytes in (b"", r.NEW, r.RESUMED + msg, r.NEW + msg + r.PONG, r.RESUMED + msg[:-1] + r.PONG,
                             r.RESUMED + msg*2 + r.PONG, r.RESUMED + delivery("head-C", 0) + r.PONG,
                             r.RESUMED + delivery("head-C", topic="other") + r.PONG,
                             r.RESUMED + delivery("head-C", flags=0x33) + r.PONG,
                             r.RESUMED + delivery("", flags=0x32) + r.PONG):
            with self.subTest(packet=packet_bytes), self.assertRaises(ValueError):
                r.observe(guest(packet_bytes), CLIENT, EVENTS[1:])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            r.observe(guest(r.RESUMED + msg + r.PONG), CLIENT, EVENTS)

    def test_missing_transition_cannot_be_substituted_by_final_value(self):
        same = delivery("head-C", 10) + delivery("head-C", 11)
        with self.assertRaisesRegex(ValueError, "delivery sequence"):
            r.observe(guest(r.RESUMED + same + r.PONG), CLIENT, EVENTS)

    def test_queue_must_be_confirmed_empty_and_duplicate_exact(self):
        response = r.RESUMED + delivery("head-C") + r.PONG
        retry = r.RESUMED + delivery("head-C", flags=0x3a) + r.PONG
        for incorrect in (r.NEW + r.PONG, response, r.RESUMED + delivery("wrong", flags=0x3a) + r.PONG):
            with self.assertRaises(ValueError):
                r.observe(guest(response, incorrect), CLIENT, EVENTS[1:])
        with self.assertRaisesRegex(ValueError, "queued"):
            r.observe(guest(response, retry, retry), CLIENT, EVENTS[1:])

    def test_order_and_later_bad_settings_matter(self):
        self.assertIn("first", r.assess(CLIENT, True, ["head-B", "head-C"]))
        self.assertIn("later", r.assess(CLIENT, True, ["head-C", "head-B", "head-C"]))
        self.assertIsNone(r.assess(CLIENT, True, ["head-C"]))

    def test_lock_covers_client_and_request(self):
        before = gate.launch_id("a"*64, "b"*64, FULL, CLIENT)
        for plan, other in ((LAST, CLIENT), (FULL, dict(CLIENT, client_id="Other")), (FULL, None)):
            self.assertNotEqual(before, gate.launch_id("a"*64, "b"*64, plan, other))

    def test_only_exact_initial_qos_and_value(self):
        prefix = r.NEW + b"\x90\x03\0\1"
        for reply in (prefix+b"\0", prefix+b"\1"+delivery("head-A", flags=0x33), prefix+b"\1"):
            with self.assertRaises(ValueError):
                r.enroll(guest(reply + r.PONG), CLIENT, {TOPIC: "expected"})

    def test_initial_absence_followed_by_control(self):
        r.enroll(guest(r.NEW + b"\x90\x03\0\1\1" + r.PONG, r.RESUMED + r.PONG), CLIENT, {})


class Receipt(unittest.TestCase):
    def check(self, record=RECORD, pin=PIN, plan=FULL, status=3):
        proc = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), "check-gate",
                               "--record", str(record), "--receipt", pin, "--plan", plan, "--json"],
                              capture_output=True)
        self.assertEqual(proc.returncode, status, proc.stderr or proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], status)
        self.assertFalse(result["deployment"])
        return result

    def test_identical_retained_scores_different_client_outcomes(self):
        result = self.check(status=2)
        self.assertIsNone(result["qualified"])
        self.assertEqual(result["requested"], FULL)
        rows = result["observations"]
        self.assertEqual(set(rows), set(r.PLANS))
        self.assertEqual(rows[FULL]["baseline_sha256"], rows[LAST]["baseline_sha256"])
        self.assertIsNone(rows[LOST]["baseline_sha256"])
        for row in rows.values():
            self.assertEqual(row["met"], row["total"])
        self.assertEqual(rows[FULL]["returning"]["delivered"], ["head-B", "head-C"])
        self.assertEqual(rows[LAST]["returning"]["delivered"], ["head-C"])
        self.assertEqual(rows[LOST]["returning"]["delivered"], [])
        self.assertFalse(rows[LOST]["returning"]["session_present"])
        self.assertTrue(rows[FULL]["errors"])
        self.assertFalse(rows[LAST]["errors"])
        self.assertTrue(rows[LOST]["errors"])

    def test_no_substitutions(self):
        for plan in (LAST, LOST, "backup-journal"):
            self.check(plan=plan)
        self.check(pin="0"*64)
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp)/"record"
            shutil.copytree(RECORD, record)
            raw = parse((record/"gate.json").read_bytes())
            raw["returning"]["client_id"] = "Other"
            data = encoded(raw) + b"\n"
            (record/"gate.json").write_bytes(data)
            self.assertIn("binding", self.check(record, digest(data))["error"])

    def test_missing_evidence_stops_even_if_outer_hashes_are_recomputed(self):
        from recovery import imported
        from recovery.engine import identity
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp)/"record"
            shutil.copytree(RECORD, record)
            trial = record/"trial"
            serial = trial/"serial.jsonl"
            raw = parse((record/"gate.json").read_bytes())
            # Suppress the last returning-client check but leave a valid outer
            # manifest. The serial interpreter, not the reported verdict, must fail.
            lines = serial.read_bytes().splitlines(keepends=True)
            index = next(i for i, line in enumerate(lines) if b"IAIAANAA" in line)
            self.assertIn(b"SOCKET_RC=0", lines[index])
            lines[index] = lines[index].replace(b"IAIAANAA", b"IAIAAA==")
            serial.write_bytes(b"".join(lines))
            raw["trial"] = identity({name: (trial/name).read_bytes() for name in imported.FILES})
            data = encoded(raw) + b"\n"
            (record/"gate.json").write_bytes(data)
            self.assertIn("PINGRESP", self.check(record, digest(data))["error"])


if __name__ == "__main__":
    unittest.main()
