#!/usr/bin/env python3
"""Run recorded host controls and report this source tree's local identity."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = "rollout-proof-host"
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


def host_requirements():
    return {"Python 3.10+": sys.version_info >= DOCTOR_MINIMUM,
                "POSIX host": os.name == "posix",
                "host CLI and recovery package": all((ROOT / n).is_file() for n in
                                                     ("rollback.py", "recovery/__init__.py")),
                "bundled control evidence": all((ROOT / n).is_dir() for n in
                                                 ("evidence/return/receipt", "evidence/publisher/receipt",
                                                  "evidence/import/receipt"))}


def doctor(developer):
    required = host_requirements()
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


def install(prefix):
    """Create a single user-owned launcher without replacing existing files."""
    if os.name != "posix" or sys.version_info < DOCTOR_MINIMUM:
        print("Install needs a POSIX host and Python 3.10 or newer.", file=sys.stderr)
        return 1
    try:
        chosen = prefix.expanduser()
        if chosen.is_symlink():
            raise ValueError("choose an existing real prefix directory, not a symlink")
        destination = chosen.resolve(strict=True)
        if destination == ROOT or ROOT in destination.parents:
            raise ValueError("choose a prefix outside the source checkout")
        interpreter = Path(sys.executable).absolute()
        entry = Path(__file__).resolve()
        if not interpreter.is_file() or not all(host_requirements().values()):
            raise ValueError("use a complete local checkout and Python; run doctor first")
        command = (f"#!/bin/sh\nexec {shlex.quote(str(interpreter))} -BS "
                   f'{shlex.quote(str(entry))} "$@"\n')
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(destination, flags)
        try:
            info = os.fstat(parent)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise ValueError("choose a user-owned prefix that is not group- or world-writable")
            try:
                os.mkdir("bin", mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
            binary = os.open("bin", flags, dir_fd=parent)
            try:
                info = os.fstat(binary)
                if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                    raise ValueError("choose a user-owned bin directory that is not group- or world-writable")
                # Publish complete bytes atomically. link() refuses any existing
                # entry (including symlinks), so reinstall never clobbers it.
                temporary = "." + LAUNCHER + "." + secrets.token_hex(12)
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=binary)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(os.fsencode(command))
                        stream.flush()
                        os.fchmod(stream.fileno(), 0o700)
                    os.link(temporary, LAUNCHER, src_dir_fd=binary, dst_dir_fd=binary,
                            follow_symlinks=False)
                finally:
                    os.unlink(temporary, dir_fd=binary)
            finally:
                os.close(binary)
        finally:
            os.close(parent)
    except FileExistsError:
        print(f"Not installed: {LAUNCHER} already exists in the prefix. Nothing overwritten.",
              file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print("Not installed:", str(exc), file=sys.stderr)
        return 1
    print("Installed:", str(destination / "bin" / LAUNCHER))
    print("Source:", ROOT)
    print("Python:", interpreter)
    print("PATH was not changed.")
    return 0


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
    installer = commands.add_parser("install", help="install the host command into your explicit local prefix")
    installer.add_argument("--prefix", type=Path, required=True,
                           help="an existing directory you own, outside the checkout")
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
    if args.command == "install":
        return install(args.prefix)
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
