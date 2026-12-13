"""Drive the real handoff CLI and replay both orders without a VM."""
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import handoff
from recovery.contract import digest, encoded, parse

RECORD = ROOT / "evidence/handoff"
EXAMPLE = ROOT / "examples/handoff"
APP = ROOT / "examples/publisher/station-check.py"
DRIVER = ROOT / "examples/publisher/station-handoff.py"
GATE = "2a85156cd01fd2da9aaa9f12d9e1d084b3413bf84d327b0f246d8779d039d76b"
PINS = {
    "both": ("b7f01c7179e7ac0870d7831843bb4a8f72d9336cb5ea1a8ab860a97f69313801",
             "95b2fbb4a022229596accd749be30c0c3e09ecb444b9bc933fd6807dde1c81c6"),
    "A-then-B": ("599e8c28953be3ae5d2581ee04ee49b25aa43a1c604bdf207a514de8bea2ced6",
                 "ba6cc3dc79ae21a4294a938e7c418c69d675e38cae318e10b4d3e3529703df8f"),
}
COMMON = ["--record", RECORD / "gate", "--receipt", GATE, "--plan", "session-latest"]


def cli(*args, status):
    proc = subprocess.run([sys.executable, "-BS", str(ROOT / "rollback.py"), *map(str, args)],
                          capture_output=True, text=True)
    if proc.returncode != status:
        raise AssertionError((status, proc.returncode, proc.stdout, proc.stderr))
    return proc.stdout


class Handoff(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.dir = Path(space.name)
        self.task = parse((RECORD / "both/request.json").read_bytes())
        self.run = PINS["both"][0]
        self.source = handoff.context(self.task, RECORD / "gate")
        self.raw = parse((RECORD / "both/result.json").read_bytes())

    def check(self, order="both", status=2, trial=None, result=None, requested=None):
        out = json.loads(cli("check-handoff", *COMMON, "--order", requested or order,
                             "--trial", trial or RECORD / order, "--run", PINS[order][0],
                             "--result", result or PINS[order][1], "--json", status=status))
        self.assertEqual(out["status"], status)
        self.assertEqual(out["qualified"], None if status else order)
        self.assertFalse(out["deployment"])
        return out

    def prepare(self, policy, status=0, second=None):
        f = self.dir / "policy.json"
        f.write_bytes(encoded(policy))
        trial = self.dir / "trial"
        out = cli("handoff-plan", *COMMON, "--order", "both", "--policy", f, "--out", trial,
                  "--application", APP, "--driver", DRIVER, "--check", APP, "--version", "station.1",
                  "--cache-a", EXAMPLE / "A.ini", "--cache-b", second or EXAMPLE / "B.ini", status=status)
        if status == 0:
            return trial, re.search(r"Run SHA256: (\w{64})", out).group(1)
        self.assertFalse(trial.exists())

    def stop(self, data):
        with self.assertRaises(ValueError):
            handoff.replay(self.task, self.run, self.source, data)

    def test_real_shared_checkpoint_old_owner_then_new_vs_reverse(self):
        out = self.check()
        self.assertEqual(out["queued"], {"A": ["standard"], "B": []})
        self.assertNotEqual(out["backup"], out["checkpoint"])
        good, bad = (out["results"][k] for k in handoff.ORDERS)
        self.assertEqual(good["status"], "PASS")
        self.assertEqual(bad["failures"], ["both active at step 1 (B)"])
        self.assertEqual(good["delivered"], bad["delivered"])
        self.assertEqual(good["steps"][0], bad["steps"][0])
        self.assertEqual(good["steps"][-1], bad["steps"][-1])
        self.assertEqual(bad["steps"][1]["roles"], {"A": "active", "B": "active"})

    def test_safe_order_must_be_separately_pinned(self):
        out = self.check("A-then-B", 0)
        self.assertEqual(out["results"]["B-then-A"]["status"], "HOLD")
        self.check(requested="A-then-B", status=3)
        self.check(order="A-then-B", requested="both", status=3)

    def test_replay_never_boots_a_guest_or_calls_the_app(self):
        with mock.patch.object(handoff.guest, "boot_guest", side_effect=AssertionError), \
                mock.patch.object(handoff.effect, "sample", side_effect=AssertionError):
            facts = handoff.replay(self.task, self.run, self.source, self.raw)
        self.assertEqual(facts["results"]["B-then-A"]["status"], "HOLD")

    def test_every_missing_read_is_a_stop(self):
        for i in range(len(self.raw["samples"])):
            for slot in ("A", "B", None):
                changed = copy.deepcopy(self.raw)
                if slot:
                    del changed["samples"][i]["pair"][slot]
                else:
                    del changed["samples"][i]
                self.stop(changed)

    def test_swapped_replayed_and_extra_samples(self):
        for i, j in ((0, 5), (1, 2), (6, 7), (3, 4)):
            changed = copy.deepcopy(self.raw)
            changed["samples"][i] = changed["samples"][j]
            self.stop(changed)
        self.raw["samples"].append(self.raw["samples"][-1])
        self.stop(self.raw)

    def test_unknown_role_inconsistent_state_and_wrong_seed(self):
        for key, val in (("output", "ff"), ("confirm", "1"*64), ("state", "0"*64)):
            changed = copy.deepcopy(self.raw)
            changed["samples"][0]["pair"]["A"][key] = val
            self.stop(changed)

    def test_an_outer_digest_cannot_hide_a_gap_or_a_different_run(self):
        (self.dir / "request.json").write_bytes(encoded(self.task) + b"\n")
        for changed in (self.raw, parse((RECORD / "A-then-B/result.json").read_bytes())):
            if changed is self.raw:
                del changed["samples"][6]
            else:
                changed["run"] = self.run
            buf = encoded(changed) + b"\n"
            (self.dir / "result.json").write_bytes(buf)
            self.check(trial=self.dir, result=digest(buf), status=3)

    def test_witness_required_before_after_and_at_each_step(self):
        rows = self.raw["serial"]
        markers = [i for i, v in enumerate(rows) if "echo HOST_STEP=" in v]
        self.assertEqual(len(markers), len(self.raw["samples"]))
        for i in [0, *markers, len(rows)-1]:
            self.stop(dict(self.raw, serial=rows[:i] + rows[i+1:]))
        rows[markers[1]], rows[markers[2]] = rows[markers[2]], rows[markers[1]]
        self.stop(self.raw)

    def test_cannot_combine_different_backups_or_checkpoints(self):
        facts = handoff.replay(self.task, self.run, self.source, self.raw)
        for field in ("backup", "checkpoint"):
            sha = facts[field]
            indices = [i for i, line in enumerate(self.raw["serial"])
                       if "sha256 state.db" in line and sha in line]
            self.assertEqual(len(indices), 2)
            changed = copy.deepcopy(self.raw)
            i = indices[-1]
            changed["serial"][i] = changed["serial"][i].replace(sha, "0"*64)
            self.stop(changed)

    def test_reject_ambiguous_or_unrelated_worker_policy(self):
        policy = self.task["policy"]
        for k, val in (("client_id", "CounterA"), ("client_id", "QueueDesk"), ("topic", "counter/a"),
                       ("topic", "unlisted"), ("semantics", "event"), ("queue_at_backup", "unknown"),
                       ("first", "old"), ("active", "standard,en\n"), ("target", "unknown"),
                       ("before", "unknown"), ("command", "unexpected")):
            changed = copy.deepcopy(policy)
            changed["workers"]["B"][k] = val
            with self.assertRaises(ValueError):
                handoff.context(dict(self.task, policy=changed), RECORD / "gate")
        self.prepare(dict(policy, tip=635), status=3)
        self.prepare(policy, status=3, second=EXAMPLE / "A.ini")
        policy["workers"]["A"]["queue_at_backup"] = "empty"
        self.prepare(policy, status=3)

    def test_single_use_preflight_and_failed_boot(self):
        trial, pin = self.prepare(self.task["policy"])
        self.assertNotEqual(pin, self.run)
        opts = dict(record=RECORD / "gate", image=self.dir, application=APP, check=APP, driver=DRIVER,
                    cache_a=EXAMPLE / "A.ini", cache_b=EXAMPLE / "B.ini", apply=None, inspect=None)
        with mock.patch.object(handoff.imported, "check_guest"), \
                mock.patch.object(handoff.guest, "boot_guest", side_effect=ValueError("offline")) as boot:
            with self.assertRaisesRegex(ValueError, "different driver"):
                handoff.observe(trial, pin, **dict(opts, cache_b=EXAMPLE / "A.json"))
            boot.assert_not_called()
            with self.assertRaisesRegex(ValueError, "offline"):
                handoff.observe(trial, pin, **opts)
            with self.assertRaisesRegex(ValueError, "reused"):
                handoff.observe(trial, pin, **opts)
            boot.assert_called_once()
        self.assertEqual((trial / "result.json").read_bytes(), b"")


if __name__ == "__main__":
    unittest.main()
