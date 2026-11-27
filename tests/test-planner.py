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
        case "$order" in 'upgrade d c b a'|'upgrade a c e b d') ok=0 ;; esac
    fi
    printf '%s ok %s\n' "$step" "$ok"
done
""")
        adapter.chmod(0o755)

    def plan(self, components, pairs):
        manifest = self.root / "workload.conf"
        lines = ["name test", "adapter adapter", "expect ok 1"]
        lines.extend(f"component {component}" for component in components)
        lines.extend(f"commute {direction} {left} {right}"
                     for direction in ("upgrade", "rollback") for left, right in pairs)
        manifest.write_text("\n".join(lines) + "\n")
        completed = subprocess.run([str(self.checker), "plan", str(manifest)], text=True, capture_output=True)
        events = [json.loads(line) for line in completed.stdout.splitlines()]
        return completed.returncode, [row for row in events if row.get("direction") == "upgrade"]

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


if __name__ == "__main__":
    unittest.main()
