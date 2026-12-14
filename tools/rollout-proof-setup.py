#!/usr/bin/env python3
"""Run recorded host controls and report this source tree's local identity."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DOCTOR_MINIMUM = (3, 10)
ROOT_FILES = ("rollback.py", "verify-report.py", "report_html.py", "report.css",
              "mqtt_recovery.py", "rt_moms.py", "verify-recovery-choices.py",
              "tools/rollout-proof-setup.py")
CASES = {
    "pass": ("example", "receipt"),
    "hold": ("example", "receipt", "--plan", "backup-positive"),
    "stop": ("check-gate", "--record", str(ROOT / "evidence/return/receipt"),
             "--plan", "session-journal", "--receipt", "0" * 64),
}


def git(*args):
    # Do not report a parent repository, a caller-supplied alternate
    # index/worktree, or a guessed revision for an extracted archive.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(ROOT), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=5, check=True, text=True)
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def identity():
    top = git("rev-parse", "--show-toplevel")
    revision, worktree = None, "unknown"
    if top and Path(top.rstrip("\n")).resolve() == ROOT:
        commit = git("rev-parse", "--verify", "HEAD^{commit}")
        status = git("status", "--porcelain=v1", "--untracked-files=normal")
        if commit and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\n", commit):
            revision = commit.rstrip("\n")
            if status is not None:
                worktree = "dirty" if status else "clean"
    paths = sorted([*ROOT_FILES, *[p.relative_to(ROOT).as_posix()
                                  for p in (ROOT / "recovery").glob("*.py")]])
    try:
        if "recovery/__init__.py" not in paths:
            raise OSError("missing recovery package")
        fingerprints = [path + "\0" + hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
                        for path in paths]
        fingerprint = hashlib.sha256("\n".join(fingerprints).encode()).hexdigest()
    except OSError:
        fingerprint = None
    return {"git_commit": revision, "worktree": worktree,
            "host_tools_sha256": fingerprint, "identity_scope": "host-tools/1"}


def doctor(developer):
    required = {"Python 3.10+": sys.version_info >= DOCTOR_MINIMUM,
                "POSIX host": os.name == "posix",
                "host CLI and recovery package": all((ROOT / n).is_file() for n in
                                                     ("rollback.py", "recovery/__init__.py")),
                "bundled control evidence": all((ROOT / n).is_dir() for n in
                                                 ("evidence/return/receipt", "evidence/publisher/receipt",
                                                  "evidence/import/receipt"))}
    if developer:
        try:
            import sqlite3
        except ImportError:
            sqlite_ok = False
        else:
            try:
                with sqlite3.connect(":memory:") as db:
                    sqlite_ok = db.execute("SELECT 1").fetchone() == (1,)
            except sqlite3.Error:
                sqlite_ok = False
        git_version = git("--version") or ""
        version = re.match(r"git version (\d+)\.(\d+)", git_version)
        required.update({"Python SQLite module": sqlite_ok,
                         "Git 2.28+ (init -b)": bool(version and
                                                    tuple(map(int, version.groups())) >= (2, 28)),
                         "Bash": bool(shutil.which("bash")),
                         "C compiler": bool(shutil.which(os.environ.get("CC", "cc")))})
    for label, present in required.items():
        print(f"{'OK' if present else 'MISSING'}: {label}")
    print("Host prerequisites only. No QNX SDK, guest, broker, or production access checked.")
    return 0 if all(required.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="store_true", help="show revision and scoped content fingerprint")
    commands = parser.add_subparsers(dest="command")
    version = commands.add_parser("version", help="show revision and scoped content fingerprint")
    version.add_argument("--json", action="store_true")
    check = commands.add_parser("doctor", help="list local prerequisites without installing anything")
    check.add_argument("--developer", action="store_true", help="also check host test prerequisites")
    start = commands.add_parser("start", help="recompute a bundled recording; no guest or application")
    start.add_argument("--case", choices=CASES, default="pass",
                       help="pass, measured hold, or deliberately stale pin (stop)")
    start.add_argument("--json", action="store_true", help="return the underlying verifier's JSON")
    args = parser.parse_args()
    if args.version or args.command == "version":
        found = identity()
        if getattr(args, "json", False):
            print(json.dumps(found, sort_keys=True))
        else:
            print("Git commit:", found["git_commit"] or "unknown (archive, Git unavailable, or no usable HEAD)")
            print("Git worktree:", found["worktree"])
            print("Host tools SHA256:", found["host_tools_sha256"] or "unavailable")
            print("Scope: host-tools/1 only, not evidence, manifest, native build or whole archive.")
        return 0 if found["host_tools_sha256"] else 1
    if args.command == "doctor":
        return doctor(args.developer)
    if args.command == "start":
        if sys.version_info < DOCTOR_MINIMUM:
            print("STOP: Python 3.10 or newer is required.", file=sys.stderr)
            return 3
        return subprocess.run([sys.executable, "-BS", str(ROOT / "rollback.py"),
                               *CASES[args.case], *(["--json"] if args.json else [])],
                              cwd=ROOT).returncode
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
