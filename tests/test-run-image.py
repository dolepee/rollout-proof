#!/usr/bin/env python3
"""Check the image-runner invocation with a fake QEMU and a fake verifier."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
QEMU_STUB = """#!/bin/sh
set -eu
printf '%s\\n' "$@" > "$QEMU_ARGUMENTS"
while [ "$#" -gt 0 ]; do
    if [ "$1" = "-serial" ]; then
        shift
        case "$1" in
            file:*) printf '%s=0\\n' "$MOCK_TERMINAL" > "${1#file:}"; exit 0 ;;
        esac
        exit 2
    fi
    shift
done
exit 2
"""
VERIFIER_STUB = """#!/bin/sh
set -eu
printf '%s\\n' "$@" > "$VERIFY_ARGUMENTS"
"""


def executable(path, text):
    path.write_text(text)
    path.chmod(0o700)


class ImageRunner(unittest.TestCase):
    def test_missing_or_unbuilt_image_stops_before_qemu(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unbuilt = root/"unbuilt"
            unbuilt.mkdir()
            incomplete = root/"missing-backing-file"
            incomplete.mkdir()
            for image_file in ("ifs.bin", "disk-qemu.vmdk"):
                (incomplete/image_file).write_text("fixture for stub only")
            emulator = root/"emulator-stub"
            marker = root/"emulator-was-called"
            executable(emulator, '#!/bin/sh\nprintf called > "$EMULATOR_MARKER"\n')
            for image in (root/"missing", unbuilt, incomplete):
                with self.subTest(image=image.name):
                    r = subprocess.run(["bash", str(ROOT/"run-image.sh"), str(image)],
                                       cwd=root, capture_output=True, text=True, timeout=4,
                                       env=dict(os.environ, ROLLOUT_QEMU=str(emulator),
                                                EMULATOR_MARKER=str(marker)))
                    self.assertEqual(r.returncode, 1, (r.stdout, r.stderr))
                    self.assertIn("Build it first with bash build-image.sh", r.stderr)
                    self.assertIn("ifs.bin, disk-qemu, and disk-qemu.vmdk", r.stderr)
                    self.assertNotIn("No such file or directory", r.stderr)
                    self.assertFalse(marker.exists())
                    self.assertFalse((image/".rollout-run").exists())
                    self.assertEqual(list(image.glob("failed-run.*")), [])

    def test_all_runner_modes_disable_the_guest_nic_once(self):
        modes = (
            ("standard", None, "ROLLOUT_QEMU_STATUS", ["--require-reviewed", "--require-provenance"]),
            ("require-mqtt", "--require-mqtt", "ROLLOUT_QEMU_STATUS", ["--require-mqtt", "--require-provenance"]),
            ("mqtt-recovery", "--mqtt-recovery", "MQTT_RECOVERY_QNX_STATUS", ["--require-mqtt", "--require-provenance"]),
            ("rt-moms", "--rt-moms", "RTMOMS_QNX_STATUS", ["--require-provenance"]),
        )
        for name, mode, terminal, verify_flags in modes:
            with self.subTest(mode=name), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp).resolve()
                inbox = work/"image"
                inbox.mkdir()
                for image_file in ("ifs.bin", "disk-qemu", "disk-qemu.vmdk"):
                    (inbox/image_file).write_text("fixture for stub only")
                bin_dir = work/"bin"
                bin_dir.mkdir()
                suite = work/"synthetic-suite.txt"
                suite.write_text("placeholder for argument verification only\n")
                qemu = bin_dir/"qemu-stub"
                executable(qemu, QEMU_STUB)
                executable(bin_dir/"python3", VERIFIER_STUB)
                qemu_args_path, verify_args_path = work/"qemu.args", work/"verify.args"
                env = dict(os.environ, ROLLOUT_QEMU=str(qemu), ROLLOUT_QEMU_TIMEOUT_SECONDS="5",
                           QEMU_ARGUMENTS=str(qemu_args_path), VERIFY_ARGUMENTS=str(verify_args_path),
                           MOCK_TERMINAL=terminal, PATH=str(bin_dir)+os.pathsep+os.environ.get("PATH", os.defpath))
                command = ["bash", str(ROOT/"run-image.sh"), str(inbox)]
                supplemental = name in ("mqtt-recovery", "rt-moms")
                if mode:
                    command.append(mode)
                if supplemental:
                    command.append(str(suite))
                run = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, timeout=12)
                self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))

                args = qemu_args_path.read_text().splitlines()
                self.assertEqual(args.count("-nic"), 1, args)
                self.assertEqual(args[args.index("-nic")+1], "none", args)
                self.assertFalse({"-net", "-netdev"}.intersection(args), args)
                self.assertEqual((inbox/"evidence.log").read_text(), terminal+"=0\n")
                staged = str(inbox/".rollout-run/evidence.log")
                report = [str(ROOT/"verify-report.py"), str(suite) if supplemental else staged, *verify_flags]
                if supplemental:
                    report += [mode, staged]
                if name == "mqtt-recovery":
                    report += ["--mqtt-recovery-adapter", str(inbox/"evidence.adapter.sha256")]
                self.assertEqual(verify_args_path.read_text().splitlines(), report)


if __name__ == "__main__":
    unittest.main()
