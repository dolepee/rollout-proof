"""Check the documented front door and fail-closed errors through the public CLI."""
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RETURNING = ROOT/"evidence/return/receipt"
RETURN_PIN = "08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec"


class EntryGuide(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-BS", *map(str, args)], cwd=ROOT,
                              capture_output=True, text=True, timeout=20)

    def returning_check(self, root, *args):
        return self.run_cli("rollback.py", "check-gate", "--record", root, "--plan", "session-journal",
                            "--receipt", RETURN_PIN, *args)

    def test_readme_first_commands_use_only_this_checkout(self):
        readme = (ROOT/"README.md").read_text()
        first = readme.split("## Start here:", 1)[1].split("## Check the returning worker", 1)[0]
        cmds = first.split("\n```sh\n", 1)[1].split("\n```", 1)[0].splitlines()
        self.assertEqual(len(cmds), 2)
        expected = (
            (2, ("HOLD: backup-positive", "station/banner: deleted value returned", "the recorded guest run")),
            (0, ("QUALIFIED IN REHEARSAL", "HOLD", '"audit": [3]')),
        )
        for line, (status, substrings) in zip(cmds, expected):
            with self.subTest(command=line):
                command = shlex.split(line, comments=True)
                self.assertEqual(command.pop(0), "python3")
                p = self.run_cli(*command)
                self.assertEqual(p.returncode, status, (p.stdout, p.stderr))
                for fragment in substrings:
                    self.assertIn(fragment, p.stdout)

    def test_earlier_suite_discloses_source_and_writes_standalone_report(self):
        with tempfile.TemporaryDirectory(prefix="evidence report ") as tmp:
            html = Path(tmp)/"report.html"
            readme = (ROOT/"README.md").read_text().split("## Verify the earlier native suite", 1)[1]
            command = readme.split("\n```sh\n", 1)[1].split("\n```", 1)[0].replace("\\\n", "")
            args = shlex.split(command)
            self.assertEqual(args.pop(0), "python3")
            self.assertEqual(args[-2:], ["--html", "rollout-report.html"])
            p = self.run_cli(*args[:-1], html)
            self.assertEqual(p.returncode, 0, (p.stdout, p.stderr))
            self.assertIn("Evidence source commit: 1d21f403c345d2685f3175c2a8f55a128d0a7734", p.stdout)
            self.assertIn("not a check of the current Git HEAD", p.stdout)
            text = html.read_text()
            self.assertRegex(text, r"(?i)<!doctype html>")
            self.assertNotRegex(text, r"""(?i)(?:src|href)\s*=\s*["'](?:https?:)?//""")

    def test_invalid_invocation_is_distinct_from_independently_pinned_evidence_stop(self):
        parse = self.run_cli("rollback.py", "example", "receipt", "--wrong-flag")
        self.assertEqual(parse.returncode, 3)
        self.assertEqual(parse.stdout, "")
        self.assertIn("STOP: invalid invocation (exit 3)", parse.stderr)
        self.assertIn("--help", parse.stderr)
        usage = self.run_cli("rollback.py", "check-shared", "--json")
        self.assertEqual(usage.returncode, 3)
        self.assertEqual(usage.stderr, "")
        self.assertEqual(json.loads(usage.stdout), dict(
            status=3, qualified=None, deployment=False,
            error="missing required command or options; "
                  "use rollback.py --help, then add --help after the subcommand for its options."))
        failed = self.run_cli("rollback.py", "check-gate", "--record", RETURNING,
                              "--plan", "session-journal", "--receipt", "0"*64, "--json")
        self.assertEqual(failed.returncode, 3)
        self.assertEqual(failed.stderr, "")
        value = json.loads(failed.stdout)
        self.assertEqual(set(value), {"status", "qualified", "error", "deployment"})
        self.assertEqual((value["status"], value["qualified"], value["deployment"]), (3, None, False))
        self.assertIn("wrong gate receipt", value["error"])

    def test_extra_evidence_entries_are_named_but_never_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"receipt"
            shutil.copytree(RETURNING, folder)
            self.assertEqual(self.returning_check(folder).returncode, 2)
            for part, name in ((".", ".DS_Store"), ("export", "notes.txt"),
                               ("export/source", "scratch\nline"), ("trial", "x"*120)):
                with self.subTest(part=part, name=name):
                    entry = folder/part/name
                    entry.write_text("not part of receipt")
                    stopped = self.returning_check(folder, "--json")
                    self.assertEqual(stopped.returncode, 3, (stopped.stdout, stopped.stderr))
                    error = json.loads(stopped.stdout)["error"]
                    self.assertIn("unexpected " + json.dumps(name[:64] + ("..." if len(name) > 64 else "")), error)
                    self.assertNotIn("\n", error)
                    self.assertNotIn(str(folder), error)
                    self.assertIn("clean directory", error)
                    self.assertEqual(entry.read_text(), "not part of receipt")  # verifier never deletes it
                    entry.unlink()
            actual = folder/"gate.json"
            moved = Path(tmp)/"untouched.json"
            actual.rename(moved)
            p = self.returning_check(folder)
            self.assertEqual(p.returncode, 3)
            self.assertIn('missing "gate.json"', p.stderr)
            actual.symlink_to(moved)
            self.assertEqual(self.returning_check(folder).returncode, 3)
            self.assertTrue(actual.is_symlink())
            actual.unlink()
            moved.rename(actual)
            self.assertEqual(self.returning_check(folder).returncode, 2)

    def test_guided_public_pins_are_copyable_qualified_broker_only(self):
        guide = (ROOT/"docs/shared-app.md").read_text()
        fixture = guide.split("### Try the qualifying broker inputs from this checkout", 1)[1]
        command = fixture.split("\n~~~sh\n", 1)[1].split("\n~~~", 1)[0].replace("\\\n", "")
        args = shlex.split(command)
        self.assertEqual(args.pop(0), "python3")
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertIn("INSPECTION ONLY", result.stdout)
        self.assertIn("Verified broker evidence for the exact requested plan: journal-new-station", result.stdout)
        self.assertNotIn("qualified in rehearsal", result.stdout.lower())

    def test_missing_wrong_paho_stops_before_starting_a_guest(self):
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp)/"lab"
            lab.mkdir()
            out = Path(tmp)/"out"
            args = ("rollback.py", "gate", "--lab", lab, "--publisher", lab/"unused",
                    "--requirements", lab/"unused", "--app", ROOT/"examples/publisher/receipt-app.py",
                    "--plan", "backup-positive", "--out", out)
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 3, (p.stdout, p.stderr))
            self.assertIn("default build/paho.whl", p.stderr)
            self.assertIn("Offline check-gate does not need a wheel", p.stderr)
            self.assertFalse(out.exists())
            (lab/"paho.whl").write_bytes(b"invalid wheel used only for the preflight check")
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 3, (p.stdout, p.stderr))
            self.assertIn("wrong Paho 2.1.0 wheel SHA256", p.stderr)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
