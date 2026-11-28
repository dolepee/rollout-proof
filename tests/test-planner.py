#!/usr/bin/env python3
"""Exercise the planner with small, inspectable host-side adapter contracts."""

import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.checker = cls.root / "rollout-proof"
        subprocess.run([
            os.environ.get("CC", "cc"), "-D_XOPEN_SOURCE=700", "-std=c11", "-Wall", "-Wextra", "-Werror",
            str(ROOT / "src/rollout.c"), str(ROOT / "src/process.c"), "-o", str(cls.checker),
        ], check=True)
        adapter = cls.root / "adapter"
        adapter.write_text("""#!/bin/sh
order="$*"
shift
printf '0 ok 1\n'
step=0
for component do
    step=$((step + 1))
    ok=1
    if [ "$step" -eq "$#" ]; then
        case "$order" in
            'upgrade d c b a'|'upgrade a c e b d') ok=0 ;;
            'rollback a c f e b d') ;;
            'rollback '*)
                if [ "$#" -eq 6 ]; then ok=0; fi ;;
        esac
    fi
    printf '%s ok %s\n' "$step" "$ok"
done
""")
        adapter.chmod(0o755)

    def plan(self, components, pairs, direction="upgrade", directives=()):
        manifest = self.root / "workload.conf"
        lines = ["name test", "adapter adapter", "expect ok 1"]
        lines.extend(f"component {component}" for component in components)
        lines.extend(f"commute {direction} {left} {right}"
                     for direction in ("upgrade", "rollback") for left, right in pairs)
        lines.extend(directives)
        manifest.write_text("\n".join(lines) + "\n")
        completed = subprocess.run([str(self.checker), "plan", str(manifest)], text=True, capture_output=True)
        events = [json.loads(line) for line in completed.stdout.splitlines()]
        return completed.returncode, [row for row in events if row.get("direction") == direction]

    def test_far_end_counterexample_withholds_recommendation(self):
        status, events = self.plan("abcd", list(itertools.combinations("abcd", 2)))
        self.assertEqual(status, 3)
        audits = [row for row in events if row["event"] == "commutation_audit"]
        self.assertEqual([row["result"] for row in audits if row["method"] == "adjacent"], ["agreed"] * 3)
        reverse, = [row for row in audits if row["method"] == "class_reverse"]
        self.assertEqual((reverse["order"], reverse["alternate"], reverse["result"]),
                         ("a,b,c,d", "d,c,b,a", "counterexample"))
        coverage, = [row for row in events if row["event"] == "search_coverage"]
        self.assertEqual((coverage["native_trials"], coverage["unexecuted"]), (5, 19))
        decision, = [row for row in events if row["event"] == "decision"]
        self.assertEqual((decision["verdict"], decision["plan"]), ("inconclusive", ""))

    def test_verified_order_explicitly_reports_partial_coverage(self):
        status, events = self.plan("abcde", list(itertools.combinations("abcde", 2)))
        self.assertEqual(status, 0)
        decision, = [row for row in events if row["event"] == "decision"]
        self.assertEqual((decision["verdict"], decision["plan"], decision["scope"], decision["coverage"],
                          decision["unexecuted"], decision["audits"]),
                         ("verified", "a,b,c,d,e", "tested_order", "partial", 114, 5))
        replay = subprocess.run([
            str(self.checker), "verify", str(self.root / "workload.conf"), "upgrade", "a", "c", "e", "b", "d",
        ], text=True, capture_output=True)
        self.assertEqual(replay.returncode, 2)

    def test_independence_does_not_imply_transitive_independence(self):
        status, events = self.plan("abc", [("a", "b"), ("b", "c")])
        self.assertEqual(status, 0)
        observed = [row["order"] for row in events if row["event"] == "trial"]
        self.assertEqual(observed, ["a,b,c", "b,c,a"])

    def test_untested_rollback_alternatives_are_inconclusive(self):
        status, events = self.plan("abcdef", list(itertools.combinations("abcdef", 2)), "rollback")
        self.assertEqual(status, 3)
        result, = [row for row in events if row["event"] == "decision"]
        self.assertEqual((result["verdict"], result["reason"], result["scope"]), ("inconclusive", "untested_orders", "none"))
        replay = subprocess.run([
            str(self.checker), "verify", str(self.root / "workload.conf"), "rollback", "a", "c", "f", "e", "b", "d",
        ], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(replay.stdout.splitlines()[-1])["verdict"], "verified")

    def test_excluded_replay_has_a_policy_marker(self):
        status, _ = self.plan("ab", [], directives=["before upgrade a b"])
        self.assertEqual(status, 0)
        replay = subprocess.run([
            str(self.checker), "verify", str(self.root / "workload.conf"), "upgrade", "b", "a",
        ], capture_output=True, text=True, check=True)
        result = json.loads(replay.stdout.splitlines()[-1])
        self.assertEqual((result["scope"], result["policy"]), ("tested_order", "excluded"))

    def gate(self, direction, *order):
        result = subprocess.run([
            str(self.checker), "gate", str(self.root / "workload.conf"), direction, *order,
        ], capture_output=True, text=True)
        return result.returncode, [json.loads(line) for line in result.stdout.splitlines()]

    def test_gate_refuses_policy_excluded_order_before_rehearsal(self):
        self.plan("ab", [], directives=["before upgrade a b"])
        status, events = self.gate("upgrade", "b", "a")
        self.assertEqual(status, 2)
        self.assertEqual([row["event"] for row in events], ["rehearsal", "decision"])
        decision = events[-1]
        self.assertEqual((decision["verdict"], decision["reason"], decision["scope"], decision["plan"]),
                         ("blocked", "policy_excluded", "requested_order", ""))
        status, events = self.gate("upgrade", "a", "b")
        self.assertEqual(status, 0)
        self.assertEqual((events[-1]["policy"], events[-1]["plan"]), ("eligible", "a,b"))

    def test_gate_blocks_failed_policy_eligible_rollback(self):
        self.plan("abcdef", [], directives=[f"before rollback {left} {right}"
                                           for left, right in zip("abcde", "bcdef")])
        status, events = self.gate("rollback")
        self.assertEqual(status, 2)
        self.assertEqual((events[-1]["verdict"], events[-1]["plan"]), ("blocked", ""))
        self.assertTrue(all(row.get("direction", "rollback") == "rollback" for row in events))

    def test_budget_exhaustion_preserves_a_directly_tested_order(self):
        status, events = self.plan("abc", [], directives=["budget 1"])
        self.assertEqual(status, 3)
        result, = [row for row in events if row["event"] == "decision"]
        self.assertEqual((result["verdict"], result["plan"], result["tested_plan"]),
                         ("inconclusive", "", "a,b,c"))
        status, events = self.gate("upgrade")
        self.assertEqual(status, 3)
        self.assertEqual((events[-1]["verdict"], events[-1]["plan"]), ("inconclusive", ""))


if __name__ == "__main__":
    unittest.main()
