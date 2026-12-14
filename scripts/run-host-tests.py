#!/usr/bin/env python3
"""Run the same offline host suite locally and in CI, one test module per process."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    tests = sorted((ROOT / "tests").glob("test-*.py"))
    if not tests:
        print("No host test scripts found.", file=sys.stderr)
        return 1
    # Keep this job independent of a developer's optional native recordings
    # and guest settings. Tests that check guest invocation use their own stubs.
    env = dict(os.environ)
    env.pop("ROLLOUT_RT_MOMS_CAPTURE", None)
    failed = []
    for test in tests:
        print(f"\n== {test.relative_to(ROOT)} ==", flush=True)
        result = subprocess.run([sys.executable, "-BS", str(test)], cwd=ROOT, env=env)
        if result.returncode:
            failed.append(test.name)
    print(f"\nHost scripts: {len(tests) - len(failed)} passed, {len(failed)} failed")
    if failed:
        print("Failed:", ", ".join(failed), file=sys.stderr)
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
