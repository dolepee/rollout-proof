"""Offline, recorded QNX data only. Never launch a guest or contact a service."""
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rollback import EXAMPLES
from recovery.contract import digest, encoded, inputs, parse, policy
from recovery.engine import identity


class RollbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.record = Path(tmp.name) / "record"
        shutil.copytree(ROOT / "evidence/recovery/line", self.record)
        self.pin, self.root = EXAMPLES["line"]
        self.contract = ROOT / "examples/recovery/line.policy.json"
        self.p = policy(self.contract.read_bytes(), self.pin)

    def command(self, expected, *args):
        p = subprocess.run([sys.executable, "-BS", str(ROOT / "rollback.py"), *args, "--json"],
                           capture_output=True, text=True, cwd=self.record.parent, check=False)
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["status"], expected)
        self.assertFalse(r["deployment"])
        if expected:
            self.assertIsNone(r["qualified"])
        return r

    def run_verify(self, code, receipt):
        return self.command(code, "verify", "--record", str(self.record), "--receipt", receipt,
                            "--contract", str(self.contract), "--pin", self.pin)

    def reject_even_if_rehashed(self):
        # Deliberately isolate the semantic checks from the outer content seal.
        fresh = identity({p.name: p.read_bytes() for p in self.record.iterdir()})
        self.assertNotEqual(fresh, self.root)
        self.run_verify(3, fresh)

    def replace(self, name, before, after):
        path = self.record / name
        data = path.read_bytes()
        self.assertIn(before, data)
        path.write_bytes(data.replace(before, after, 1))

    def test_line(self):
        r = self.command(0, "example", "line")
        self.assertEqual(r["qualified"], "backup-journal")
        self.assertEqual({name: v["met"] for name, v in r["observations"].items()},
                         {"backup": 1, "backup-positive": 3, "empty-changes": 3, "backup-journal": 4})
        self.assertEqual(self.run_verify(0, self.root)["observations"], r["observations"])

    def test_second_configuration_and_complete_inventory(self):
        r = self.command(0, "example", "field")
        self.assertEqual(r["qualified"], "inventory")
        self.assertEqual(r["observations"]["backup-journal"]["met"], 5)
        self.assertEqual(r["observations"]["inventory"]["met"], 5)
        self.assertEqual(r["observations"]["backup-positive"]["met"], 4)

    def test_known_failure_never_silently_switches_to_good_plan(self):
        for name in ("backup", "empty-changes", "backup-positive"):
            self.command(2, "example", "line", "--plan", name)
        self.command(3, "example", "line", "--plan", "inventory")

    def test_missing_required_argument_is_not_a_measured_failure(self):
        r = subprocess.run([sys.executable, "-BS", str(ROOT / "rollback.py"), "verify"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)
        self.assertIn("STOP:", r.stderr)

    def test_untrusted_receipt(self):
        self.run_verify(3, "0"*64)

    def test_wrong_destination(self):
        update = dict(self.p, destination="1.5.6")
        with self.assertRaises(ValueError):
            policy(encoded(update), digest(encoded(update)))

    def test_unpinned_contract(self):
        with self.assertRaises(ValueError):
            policy(self.contract.read_bytes(), "0"*64)

    def test_missing_journal(self):
        (self.record / "journal.jsonl").unlink()
        self.run_verify(3, self.root)

    def test_missing_delete(self):
        path = self.record / "journal.jsonl"
        rows = path.read_bytes().splitlines(keepends=True)
        self.assertIn(b'"delete"', rows[1])
        path.write_bytes(rows[0] + rows[2])
        self.reject_even_if_rehashed()

    def test_reordered_journal(self):
        path = self.record / "journal.jsonl"
        rows = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(b"".join(reversed(rows)))
        self.reject_even_if_rehashed()

    def test_stale_session(self):
        path = self.record / "request.json"
        data = parse(path.read_bytes())
        data["nonce"] = "0"*64
        path.write_bytes(encoded(data))
        self.reject_even_if_rehashed()

    def test_wrong_journal(self):
        self.replace("journal.jsonl", b'"green"', b'"blue"')
        self.reject_even_if_rehashed()

    def test_wrong_publisher_revision(self):
        writer = parse((self.record / "writer.json").read_bytes())
        writer["changes"][1]["seq"] -= 1
        raw = encoded(writer)
        with self.assertRaisesRegex(ValueError, "unordered"):
            inputs(dict(self.p, writer_sha256=digest(raw)), raw)

    def test_absence_without_explicit_deletion(self):
        writer = parse((self.record / "writer.json").read_bytes())
        writer["changes"][1].update(op="put", value="legacy")
        raw = encoded(writer)
        with self.assertRaisesRegex(ValueError, "explicit deletion"):
            inputs(dict(self.p, writer_sha256=digest(raw)), raw)

    def test_wrong_inventory(self):
        base = ROOT / "evidence/recovery/field"
        c = policy((ROOT / "examples/recovery/field.policy.json").read_bytes(), EXAMPLES["field"][0])
        inv = parse((base / "inventory.json").read_bytes())
        inv["tip"] -= 1
        raw = encoded(inv)
        with self.assertRaisesRegex(ValueError, "different release"):
            inputs(dict(c, inventory_sha256=digest(raw)), (base / "writer.json").read_bytes(), raw)

    def test_wrong_old_checkpoint(self):
        path = self.record / "serial.jsonl"
        fake = re.sub(rb"SHA2-256\(state.db\)= [a-f0-9]{64}",
                      b"SHA2-256(state.db)= " + b"0"*64, path.read_bytes(), count=1)
        path.write_bytes(fake)
        self.reject_even_if_rehashed()

    def test_wrong_broker(self):
        self.replace("serial.jsonl", b"mosquitto version 1.5.5", b"mosquitto version 1.5.6")
        self.reject_even_if_rehashed()

    def test_missing_restart(self):
        path = self.record / "serial.jsonl"
        rows = path.read_bytes().splitlines(keepends=True)
        last = max(i for i, line in enumerate(rows) if b"running=" in line)
        del rows[last]
        path.write_bytes(b"".join(rows))
        self.reject_even_if_rehashed()

    def test_missing_puback(self):
        path = self.record / "journal.jsonl"
        ack = parse(path.read_bytes().splitlines()[1])["exchange"]["response"].encode()
        self.replace("serial.jsonl", ack, b"IAIAAA==")
        self.reject_even_if_rehashed()

    def test_empty_response_never_counts_as_deletion(self):
        # Replace the final retired-topic observation with CONNACK + granted
        # SUBACK only. The same-session retained control is now missing.
        path = self.record / "serial.jsonl"
        records = [parse(x) for x in path.read_bytes().splitlines()]
        for n in reversed(range(len(records))):
            m = re.search(r"echo ([A-Za-z0-9+/=]+)\|base64", records[n])
            if m and b"cfg/retired" in base64.b64decode(m[1]):
                r = re.search(r"REPLY_RC=28\r*\n([A-Za-z0-9+/=]+)", records[n])
                reply = base64.b64decode(r[1])
                self.assertIn(b"cfg/line", reply)
                self.assertNotIn(b"cfg/retired", reply)
                records[n] = records[n].replace(r[1], base64.b64encode(reply[:10]).decode())
                break
        path.write_bytes(b"".join(encoded(r) + b"\n" for r in records))
        self.reject_even_if_rehashed()

    def test_truncated_capture(self):
        path = self.record / "serial.jsonl"
        path.write_bytes(b"\n".join(path.read_bytes().splitlines()[:-1]) + b"\n")
        self.reject_even_if_rehashed()

    def test_prior_run_never_overwritten(self):
        self.command(3, "rehearse", "--guest", str(self.record.parent / "not-a-guest"),
                     "--out", str(self.record), "--contract", str(self.contract), "--pin", self.pin,
                     "--writer", str(self.record / "writer.json"))
        self.run_verify(0, self.root)


if __name__ == "__main__":
    unittest.main()
