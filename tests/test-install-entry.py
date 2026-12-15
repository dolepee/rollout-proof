"""Check the common onboarding path and disposable source-based host install."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = "tools/rollout-proof-setup.py"
COMMAND = "rollout-proof-host"


def invoked(args, cwd, env=None):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=20)


class InstallEntry(unittest.TestCase):
    def setUp(self):
        kept = tempfile.TemporaryDirectory(prefix="exercise host install ")
        self.addCleanup(kept.cleanup)
        self.scratch = Path(kept.name)
        self.empty_cwd = self.scratch / "outside source"
        self.empty_cwd.mkdir()

    def setup(self, *args, source=ROOT):
        return invoked([sys.executable, "-BS", str(source/TOOL), *map(str, args)], self.empty_cwd)

    def test_public_guides_start_with_same_executable_path(self):
        readme = (ROOT/"README.md").read_text().split("### Run the first hour controls", 1)[1].split(
            "**Direct evidence commands**", 1)[0]
        guide = (ROOT/"docs/first-hour.md").read_text().split("## 1.", 1)[1]
        expected = [["python3", "-BS", TOOL, "doctor"],
                    *[["python3", "-BS", TOOL, "start", "--case", case]
                      for case in ("pass", "hold", "stop")]]
        for prose in (readme, guide):
            blocks = re.findall(r"(?ms)^(```|~~~)sh\n(.*?)\n\1$", prose)[:2]
            cmds = [shlex.split(line, comments=True) for _, block in blocks for line in block.splitlines()]
            self.assertEqual(cmds, expected)
        for args, status in zip(expected, (0, 0, 2, 3)):
            result = invoked([sys.executable, *args[1:]], ROOT)
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)

    def test_readme_leads_with_the_pinned_cataloglab_workflow(self):
        readme = (ROOT/"README.md").read_text().split("## Start here:", 1)[1]
        catalog, rest = readme.split("### Verify CatalogLab", 1)
        self.assertNotRegex(catalog, r"(?m)^(?:```|~~~)sh$")
        catalog = rest.split("### Run the first hour controls", 1)[0]
        _, commands = re.findall(r"(?ms)^(```|~~~)sh\n(.*?)\n\1$", catalog)[0]
        # Check shape without internet access; the public guide can be run verbatim.
        result = subprocess.run(["bash", "-n"], input=commands, capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        ordered = (
            "/releases/download/dual-queue-evidence-v1",
            'curl -fsSL',
            "shasum -a 256 -c CATALOGLAB-SHA256SUMS.txt",
            "--branch dual-queue-evidence-v1",
            "python3 -BS verify-dual-queue.py --checkout ./rollout-proof",
        )
        positions = [commands.index(check) for check in ordered]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("`aba4efc`", catalog)
        for expected in ("trial-a: 2", "trial-b: 2", "trial-c: 0", "app-1: 0 / app-2: 2"):
            self.assertIn(expected, catalog)

    def test_installed_command_runs_with_prefix_only_path_and_no_git(self):
        # Include a quote in both the install directory and the source path.
        # A launcher which interpolates paths without quoting cannot pass.
        source = self.scratch / "source's archive"
        source.mkdir()
        (source/"tools").mkdir()
        shutil.copy2(ROOT/TOOL, source/TOOL)
        for name in ("recovery", "evidence"):
            shutil.copytree(ROOT/name, source/name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("rollback.py", "verify-report.py", "report_html.py", "report.css",
                     "mqtt_recovery.py", "rt_moms.py", "verify-recovery-choices.py"):
            shutil.copy2(ROOT/name, source/name)
        prefix = self.scratch / "user's private prefix"
        prefix.mkdir(mode=0o700)
        installed = self.setup("install", "--prefix", prefix, source=source)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        launcher = prefix/"bin"/COMMAND
        self.assertEqual(list((prefix/"bin").iterdir()), [launcher])
        self.assertIsNotNone(launcher.lstat())
        self.assertFalse(launcher.is_symlink())
        self.assertTrue(os.access(launcher, os.X_OK))
        env = dict(os.environ, PATH=str(prefix/"bin"))
        doctor = invoked([COMMAND, "doctor"], self.empty_cwd, env)
        self.assertEqual(doctor.returncode, 0, doctor.stderr + doctor.stdout)
        version = invoked([COMMAND, "version", "--json"], self.empty_cwd, env)
        self.assertEqual(version.returncode, 0, version.stderr + version.stdout)
        identity = json.loads(version.stdout)
        self.assertIsNone(identity["git_commit"])
        self.assertEqual(identity["worktree"], "unknown")
        self.assertRegex(identity["host_tools_sha256"], r"^[a-f0-9]{64}$")
        checkout_identity = self.setup("version", "--json")
        self.assertEqual(checkout_identity.returncode, 0, checkout_identity.stderr)
        self.assertEqual(identity["host_tools_sha256"],
                         json.loads(checkout_identity.stdout)["host_tools_sha256"])
        for case, status in (("pass", 0), ("hold", 2), ("stop", 3)):
            result = invoked([COMMAND, "start", "--case", case, "--json"], self.empty_cwd, env)
            self.assertEqual(result.returncode, status, result.stderr + result.stdout)
            found = json.loads(result.stdout)
            self.assertEqual(found["status"], status)
            self.assertIs(found["deployment"], False)
        bytes_before = launcher.read_bytes()
        duplicate = self.setup("install", "--prefix", prefix, source=source)
        self.assertEqual(duplicate.returncode, 1, duplicate.stderr + duplicate.stdout)
        self.assertIn("already exists", duplicate.stderr)
        self.assertEqual(launcher.read_bytes(), bytes_before)
        self.assertEqual(list((prefix/"bin").iterdir()), [launcher])
        launcher.unlink()
        self.assertTrue((source/"evidence/return/receipt/gate.json").is_file())
        with self.assertRaises(FileNotFoundError):
            invoked([COMMAND, "doctor"], self.empty_cwd, env)

    def test_install_does_not_replace_unrelated_paths(self):
        outside = self.scratch/"outside"
        outside.mkdir()
        sentinel = outside/"saved"
        sentinel.write_text("not our launcher")
        missing = self.scratch/"nonexistent prefix"
        self.assertEqual(self.setup("install", "--prefix", missing).returncode, 1)
        self.assertFalse(missing.exists())
        shared = self.scratch/"shared prefix"
        shared.mkdir()
        shared.chmod(0o777)
        unsafe = self.setup("install", "--prefix", shared)
        self.assertEqual(unsafe.returncode, 1, unsafe.stdout + unsafe.stderr)
        self.assertFalse((shared/"bin").exists())
        alias = self.scratch/"alias"
        alias.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.setup("install", "--prefix", alias).returncode, 1)
        prefix = self.scratch/"prefix"
        prefix.mkdir()
        bin_ = prefix/"bin"
        bin_.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.setup("install", "--prefix", prefix).returncode, 1)
        self.assertEqual(list(outside.iterdir()), [sentinel])
        bin_.unlink()
        bin_.mkdir()
        command = bin_/COMMAND
        command.symlink_to(sentinel)
        refused = self.setup("install", "--prefix", prefix)
        self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        self.assertTrue(command.is_symlink())
        self.assertEqual(list(bin_.iterdir()), [command])
        self.assertEqual(sentinel.read_text(), "not our launcher")


if __name__ == "__main__":
    unittest.main()
