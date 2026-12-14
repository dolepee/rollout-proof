"""Exercise the copyable adapter, local setup command, and archive identity."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "tools/rollout-proof-setup.py"


class OperatorPackage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="operator first hour ")
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name)

    def setup_cli(self, *args, script=SETUP, env=None):
        return subprocess.run([sys.executable, "-BS", str(script), *args],
                              capture_output=True, text=True, cwd=self.scratch,
                              timeout=20, env=env)

    def test_offline_first_hour_controls_from_outside_checkout(self):
        portable = self.setup_cli("doctor", env=dict(os.environ, PATH=""))
        self.assertEqual(portable.returncode, 0, portable.stderr + portable.stdout)
        doctor = self.setup_cli("doctor", "--developer")
        self.assertEqual(doctor.returncode, 0, doctor.stderr + doctor.stdout)
        self.assertIn("No QNX SDK", doctor.stdout)
        for case, status in (("pass", 0), ("hold", 2), ("stop", 3)):
            with self.subTest(case=case):
                result = self.setup_cli("start", "--case", case, "--json")
                self.assertEqual(result.returncode, status, result.stderr + result.stdout)
                outcome = json.loads(result.stdout)
                self.assertEqual(outcome["status"], status)
                self.assertIs(outcome["deployment"], False)
                if case == "pass":
                    self.assertEqual(outcome["qualified"], "backup-journal")
                if case == "hold":
                    self.assertIsNone(outcome["qualified"])
                    self.assertEqual(outcome["observations"]["backup-positive"]["met"], 3)
                if case == "stop":
                    self.assertIsNone(outcome["qualified"])
                    self.assertIn("wrong gate receipt", outcome["error"])

    def test_version_uses_scoped_bytes_without_git_and_changes_with_bytes(self):
        reported = self.setup_cli("version", "--json")
        self.assertEqual(reported.returncode, 0, reported.stderr)
        original = json.loads(reported.stdout)
        self.assertRegex(original["host_tools_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(original["identity_scope"], "host-tools/1")
        sandbox = self.scratch / "nested archive"
        sandbox.mkdir()
        subprocess.run(["git", "init", "-q", str(self.scratch)], check=True)
        subprocess.run(["git", "-C", str(self.scratch), "-c", "user.name=Training Fixture",
                        "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null",
                        "commit", "-qm", "Unrelated parent fixture", "--allow-empty", "--no-gpg-sign"],
                       check=True)
        (sandbox / "tools").mkdir()
        shutil.copy2(SETUP, sandbox / "tools" / SETUP.name)
        shutil.copytree(ROOT / "recovery", sandbox / "recovery", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("rollback.py", "verify-report.py", "report_html.py", "report.css",
                     "mqtt_recovery.py", "rt_moms.py", "verify-recovery-choices.py"):
            shutil.copy2(ROOT / name, sandbox / name)
        kwargs = {"script": sandbox / "tools" / SETUP.name}
        for env in (dict(os.environ), dict(os.environ, PATH="")):
            archive = self.setup_cli("version", "--json", env=env, **kwargs)
            self.assertEqual(archive.returncode, 0, archive.stderr)
            data = json.loads(archive.stdout)
            self.assertIsNone(data["git_commit"])
            self.assertEqual(data["worktree"], "unknown")
            self.assertEqual(data["host_tools_sha256"], original["host_tools_sha256"])
        with (sandbox / "rollback.py").open("ab") as edited:
            edited.write(b"\n# edited unpacked source\n")
        reader = self.setup_cli("version", "--json", **kwargs)
        self.assertNotEqual(json.loads(reader.stdout)["host_tools_sha256"], original["host_tools_sha256"])

    def test_copyable_manifest_checks_intermediate_state_in_both_directions(self):
        checker = self.scratch / "rollout-proof"
        built = subprocess.run([os.environ.get("CC", "cc"), "-D_XOPEN_SOURCE=700", "-std=c11",
                                "-Wall", "-Wextra", "-Werror", str(ROOT/"src/rollout.c"),
                                str(ROOT/"src/process.c"), "-o", str(checker)],
                               capture_output=True, text=True, timeout=20)
        self.assertEqual(built.returncode, 0, built.stderr)
        fixture = self.scratch / "training fixtures"
        shutil.copytree(ROOT / "examples/first-hour", fixture)
        (fixture / "adapter.py").chmod(0o700)
        manifest = fixture / "warehouse.conf"
        for direction, first, second in (("upgrade", "store", "writer"),
                                          ("rollback", "writer", "store")):
            for case, components in ((0, (first, second)), (2, (second, first))):
                with self.subTest(direction=direction, case=case):
                    run = subprocess.run([str(checker), "gate", str(manifest), direction, *components],
                                         cwd=self.scratch, capture_output=True, text=True, timeout=20)
                    self.assertEqual(run.returncode, case, run.stderr + run.stdout)
                    rows = [json.loads(line) for line in run.stdout.splitlines()]
                    decision, = [row for row in rows if row["event"] == "decision"]
                    if case == 0:
                        self.assertEqual(decision["verdict"], "verified")
                    else:
                        self.assertEqual(decision["verdict"], "blocked")
                        failed, = [row for row in rows if row["event"] == "step" and row["verdict"] == "blocked"]
                        self.assertEqual(failed["step"], 1)
                        self.assertEqual(failed["first_failed_metric"], "label_visible")
                    measured = [row["observed"]["label_visible"] for row in rows if row["event"] == "step"]
                    self.assertEqual(measured, [1, int(case == 0), 1])
        self.assertEqual(sorted(p.name for p in fixture.iterdir()),
                         ["adapter.py", "release-app.py", "release-job.json", "warehouse.conf"])

    def test_compatibility_guide_replays_old_and_new_without_relabeling(self):
        old = ["--record", "evidence/shared/source", "--trial", "evidence/shared/trial",
               "--receipt", "f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436",
               "--plan", "session-latest", "--result",
               "09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12"]
        new = ["--record", "evidence/checkpoint/source", "--trial", "evidence/checkpoint/empty",
               "--receipt", "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f",
               "--plan", "session-journal", "--result",
               "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"]
        older = "af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb"
        newer = "2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16"
        for args, pin, status in ((old, older, 2), (new, newer, 0), (old, newer, 3)):
            with self.subTest(status=status):
                result = subprocess.run(
                    [sys.executable, "-BS", str(ROOT/"rollback.py"), "check-shared",
                     *args, "--run", pin, "--json"], cwd=ROOT, capture_output=True, text=True,
                    timeout=20)
                self.assertEqual(result.returncode, status, result.stderr + result.stdout)
                report = json.loads(result.stdout)
                self.assertEqual(report["status"], status)
                self.assertIs(report["deployment"], False)
                if status == 3:
                    self.assertIn("different shared run or policies", report["error"])

    def test_guided_job_template_is_usable_at_recorded_broker_boundary(self):
        fixture = ROOT / "examples/first-hour"
        common = ["--record", ROOT / "evidence/checkpoint/source",
                  "--receipt", "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f",
                  "--trial", ROOT / "evidence/checkpoint/empty", "--plan", "session-journal",
                  "--run", "2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
                  "--result", "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf"]
        for legacy, status, rows in ((False, 0, ["opening"] + ["pocket"] * 3),
                                    (True, 2, ["opening", "pocket"])):
            with self.subTest(legacy=legacy):
                seed = self.scratch / f"seed-{legacy}"
                session = self.scratch / f"session-{legacy}"
                app = fixture / "release-app.py"
                job = fixture / "release-job.json"
                subprocess.run([sys.executable, "-BS", str(app), "seed", str(seed),
                                *(["--legacy-dedupe"] if legacy else [])], check=True, timeout=10)
                station, audit = seed / "board.json", seed / "ledger.sqlite"
                files = (app, job, station, audit)
                contents = [p.read_bytes() for p in files]
                run = [sys.executable, "-BS", str(ROOT/"rollback.py"), "rehearse-shared-app",
                       *map(str, common), "--job", str(job), "--trusted-app", str(app),
                       "--station-state", str(station), "--audit-state", str(audit),
                       "--session", str(session), "--json"]
                prepared = subprocess.run([*run, "--prepare"], cwd=self.scratch, capture_output=True,
                                          text=True, timeout=20)
                self.assertEqual(prepared.returncode, 0, prepared.stderr + prepared.stdout)
                approved = json.loads(prepared.stdout)["app_run"]
                self.assertFalse((session / "readbacks").exists())
                replay = subprocess.run([*run, "--approve-app-run", approved], cwd=self.scratch,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(replay.returncode, status, replay.stderr + replay.stdout)
                result = json.loads(replay.stdout)
                self.assertIs(result["deployment"], False)
                self.assertEqual(result["readbacks"]["station"][-1]["value"], "pocket")
                self.assertEqual(result["readbacks"]["audit"][-1]["value"], rows)
                self.assertEqual([p.read_bytes() for p in files], contents)


if __name__ == "__main__":
    unittest.main()
