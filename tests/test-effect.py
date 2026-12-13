"""Exercise the same app-plan and check-app commands as an operator."""
from pathlib import Path
import copy
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import effect
from recovery.contract import digest, encoded

PINS = {
    "empty": "4b4133fbb5743a2769cee2532f91590cd2a13d50d34e67af5d63a25e1a482379",
    "pending-seed": "caf3b850739410758c9d8149980ab5fda1f400caeaf8486addc3e9ea190fb263",
}
LATEST = "session-latest"
FULL = "session-journal"


def cli(*args, status=0):
    proc = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *map(str, args)], capture_output=True)
    if proc.returncode != status:
        raise AssertionError((status, proc.returncode, proc.stdout, proc.stderr))
    return proc.stdout.decode()


def write(path, payload):
    path.write_bytes(payload)


class AppCheck(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.dir = Path(space.name)
        self.paths = {k: self.dir / k for k in effect.ARTIFACTS}
        for name, path in self.paths.items():
            path.write_bytes(name.encode())
        self.paths["cache"].write_bytes(b"head-A")
        (self.dir / "expected").write_bytes(b"head-C")
        self.record = self.dir / "first"
        self.run = self.plan(self.record)

    @staticmethod
    def gate(name):
        return ["--record", ROOT/"evidence/return"/name, "--receipt", PINS[name], "--plan", LATEST]

    def plan(self, target, name="empty", status=0):
        out = cli("app-plan", *self.gate(name), "--application", self.paths["application"],
                  "--driver", self.paths["driver"], "--cache", self.paths["cache"],
                  "--check", self.paths["check"], "--before", self.paths["cache"],
                  "--expected", self.dir/"expected", "--version", "settings.1", "--out", target, status=status)
        if status == 0:
            return re.search("Run SHA256: ([0-9a-f]{64})", out).group(1)

    def observe(self, apply=write, inspect=Path.read_bytes, record=None, run=None):
        return effect.observe(record or self.record, run or self.run, apply=apply, inspect=inspect, **self.paths)

    def check(self, pin, status=0, name="empty", record=None, run=None):
        out = json.loads(cli("check-app", *self.gate(name), "--trial", record or self.record,
                              "--run", run or self.run, "--result", pin, "--json", status=status))
        self.assertEqual(out["status"], status)
        self.assertFalse(out["deployment"])
        if status:
            self.assertIsNone(out["qualified"])
        return out

    def test_initial_file_is_cloned_per_plan_and_final_state_is_not_enough(self):
        prior = []
        def update(path, payload):
            prior.append(path.read_bytes())
            write(path, payload)
        pin = self.observe(update)
        self.assertEqual(prior, [b"head-A", b"head-B", b"head-A"])
        self.assertEqual(self.paths["cache"].read_bytes(), b"head-A")
        # Offline replay must not access any program or require the original cache.
        for path in self.paths.values():
            path.unlink()
        out = self.check(pin)
        self.assertEqual(out["qualified"], LATEST)
        plans = out["observations"]
        self.assertEqual(plans[FULL]["mismatches"], [1])
        self.assertTrue(plans[FULL]["final_match"])
        self.assertEqual(plans["logical-latest"]["status"], "NOT RUN")
        self.assertEqual(plans[LATEST]["saved_sha256"], [hashlib.sha256(b"head-C").hexdigest()])

    def test_healthy_delivery_stale_output(self):
        out = self.check(self.observe(lambda path, value: None), 2)
        self.assertEqual(out["observations"][LATEST]["delivery_gate"], "PASS")
        self.assertEqual(out["observations"][LATEST]["status"], "HOLD")

    def test_app_match_cannot_clear_delivery_failure(self):
        target = self.dir / "pending"
        run = self.plan(target, "pending-seed")
        pin = self.observe(lambda p, v: write(p, b"head-C"), record=target, run=run)
        out = self.check(pin, 2, "pending-seed", target, run)["observations"][LATEST]
        self.assertEqual((out["delivery_gate"], out["status"]), ("HOLD", "MATCH"))

    def test_wrong_plan_receipt_and_reused_run(self):
        pin = self.observe()
        self.check(pin, 3, "pending-seed")
        self.check("0" * 64, 3)
        self.plan(self.record, status=3)
        with self.assertRaises(ValueError):
            self.observe()
        other = self.dir / "second"
        run = self.plan(other)
        self.assertNotEqual(run, self.run)
        (other/"result.json").write_bytes((self.record/"result.json").read_bytes())
        self.check(pin, 3, record=other, run=run)

    def test_bundled_host_readbacks_share_the_same_healthy_broker(self):
        pins = {
            "current": (0, "b62e0a7576cf48e5cdaad68f23d71e9145bd9aad9ada6694413bc435c936f55f",
                        "f66c77c3e1748204edfa2431e18751513a26a9422b7130d3dbd261982779af2f"),
            "stale": (2, "ad526377bcc9dfcbf1492e497400f1e8afdd52b274fbcdbcb169123a6c6fbc3d",
                      "d7f107850ad40104c4acc6f51d6a39e50b2693484e2977ab25350f69e4282be2"),
        }
        for name, (status, run, result) in pins.items():
            out = self.check(result, status, record=ROOT/"evidence/app"/name, run=run)
            self.assertEqual(out["observations"][LATEST]["delivery_gate"], "PASS")
            self.assertEqual(out["policy"]["driver"], digest((ROOT/"examples/publisher/station-check.py").read_bytes()))
            self.assertEqual(out["policy"]["expected"], digest(b"head-C,en\n"))

    def test_no_authority_from_a_changed_driver_checker_app_or_cache(self):
        for path in self.paths.values():
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(b"different")
                with self.assertRaises(ValueError):
                    self.observe()
                path.write_bytes(saved)
        with self.assertRaises(ValueError):
            self.observe(run="0" * 64)

    def test_readback_is_stable_bounded_and_read_only(self):
        def rewrite(path):
            path.write_bytes(path.read_bytes() + b"x")
            return path.read_bytes()
        def sidecar(path):
            (path.parent / "journal").touch()
            return path.read_bytes()
        calls = iter((b"a", b"b"))
        for check in (rewrite, sidecar, lambda p: next(calls), lambda p: None, lambda p: b"",
                      lambda p: b"x" * (effect.OUTPUT + 1), lambda p: b"wrong original"):
            with self.subTest(check=check), self.assertRaises(ValueError):
                self.observe(inspect=check)
            self.assertFalse((self.record / "result.json").exists())

    def test_reopen_disagreement_stops_before_sealing(self):
        calls = iter([b"head-A"] * 2 + [b"head-B"] * 2 + [b"head-C"] * 2 + [b"other"] * 2)
        with self.assertRaisesRegex(ValueError, "contradictory|reopening"):
            self.observe(inspect=lambda path: next(calls, path.read_bytes()))
        self.assertFalse((self.record / "result.json").exists())

    def test_no_output_and_missing_file_never_pass(self):
        self.check("0" * 64, 3)
        with self.assertRaises(ValueError):
            self.observe(lambda p, value: p.unlink())
        with self.assertRaises(ValueError):
            self.observe(lambda p, value: p.write_bytes(value))  # must return None, not a count

    def test_inconsistent_receipts_stop_even_with_fresh_outer_hash(self):
        self.observe()
        path = self.record / "result.json"
        original = json.loads(path.read_bytes())
        for mutate in (lambda s: s[LATEST].pop(), lambda s: s[FULL].reverse(),
                       lambda s: s[LATEST].__setitem__(1, s[FULL][2]),
                       lambda s: s[LATEST][1].update(output="ff"),
                       lambda s: s[LATEST][1].update(output="  "),
                       lambda s: s[LATEST][1].update(confirm="0"*64),
                       lambda s: s[LATEST][1].update(state="a"*64),
                       lambda s: s.update(extra=[]), lambda s: s[LATEST][1].update(command="invalid")):
            data = copy.deepcopy(original)
            mutate(data["observations"])
            raw = encoded(data)
            path.write_bytes(raw)
            self.check(digest(raw), 3)

    def test_changed_plan_or_stream_stops_even_with_new_request_hash(self):
        pin = self.observe()
        path = self.record / "request.json"
        origin = json.loads(path.read_bytes())
        for edit in (dict(requested=FULL), dict(streams={**origin["streams"], LATEST:["other"]}),
                     dict(policy={**origin["policy"], "expected":"b"*64}), dict(command="invalid")):
            raw = encoded(dict(origin, **edit))
            path.write_bytes(raw)
            self.check(pin, 3, run=digest(raw))

    def test_same_state_cannot_have_two_readings_or_change_on_last_reopen(self):
        self.observe()
        task = json.loads((self.record / "request.json").read_bytes())
        result = json.loads((self.record / "result.json").read_bytes())
        for same in (True, False):
            trial = copy.deepcopy(result)
            samples = trial["observations"][LATEST]
            item = samples[-1]
            if same:
                item.update(output=b"other".hex(), confirm=digest(b"other"))
            else:
                item["state"] = "9"*64
            del item["binding"]
            item["binding"] = effect.link(self.run, LATEST, 2, samples[-2]["binding"], "reopen", None, item)
            with self.assertRaisesRegex(ValueError, "contradictory|reopening"):
                effect.assess(task, self.run, trial)


if __name__ == "__main__":
    unittest.main()
