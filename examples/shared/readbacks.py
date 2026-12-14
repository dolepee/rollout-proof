"""Replay the synthetic app receipts, or explicitly rerun both apps on this host."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "evidence/shared-app"
BROKER = [
    "--record", BUNDLE / "source", "--trial", BUNDLE / "broker", "--plan", "journal-new-station",
    "--receipt", "cad8492d251af6bb11ddf97ca42bde33cb276782c6c550694eb1ec67481b96b1",
    "--run", "3a5e956ebf88946714e01df006a049bb2307752ccbca8f6f2a6685d3e5d9a15f",
    "--result", "98562410391c0080f6b82a4709e99c2a5b132d0efc9df1b39a0aa7567056e8c7",
]
# Saved outside the recorded bundles. Never regenerate these on archive replay.
CASES = {
    "healthy": (0,
                "1f94bd9d7d4724e62362ea9748f3b0252795b4b7fbb268f83503474817b877ab",
                "dadb231ef2f099ab716a22637ca1592ba172f4d7a9ce00a71f4fe27f839b57c9",
                "b9e20542f1134bcbd8fe82f6d469fd5100a40931ae9db3ee1c328d0816465e24"),
    "legacy-station": (2,
                       "eaace66811b13c09c6000b1ce9c5fbcfc4faa4011ec117201cd115b55def5810",
                       "b56d8a67652ac21f26f0b1a7599b158513aac3d20c940273ac5976fe5ec893eb",
                       "16c9c98a8fa09d0ab4114bd5772ea7e226f005a21bf5f61ab885d24cb615bbb8"),
    "legacy-audit": (2,
                     "0b73c99b110c05accb91b4bfba3558b109bfcb2677a0246de232605692cfcaa8",
                     "5458078581a30ecbbd2d6e480508c97418f1704f4dfe6d9b3bd16c7edd054580",
                     "7002a6ee07c33083383bb9a0eca1a496c264966d9d0ef666615f2343b8043ac7"),
}


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"


def fp(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def write(path, obj):
    with path.open("xb") as out:
        out.write(canonical(obj))
    return fp(path)


def cli(mode, *args, broker=BROKER):
    proc = subprocess.run([sys.executable, "-BS", str(ROOT / "rollback.py"), mode,
                           *map(str, list(broker) + list(args)), "--json"], cwd=ROOT,
                          capture_output=True, text=True, timeout=45)
    result = json.loads(proc.stdout)
    if proc.returncode not in (0, 2):
        raise ValueError(result.get("error", "unavailable rehearsal"))
    return proc.returncode, result


def verify(directory, request, run, station, audit, *, broker=BROKER):
    return cli("check-shared-app", "--app-request", request, "--app-run", run,
               "--station", directory / "station.json", "--station-receipt", station,
               "--audit", directory / "audit.json", "--audit-receipt", audit, broker=broker)


def archived(case):
    folder = BUNDLE / case
    _, run, s, a = CASES[case]
    return verify(folder, folder / "request.json", run, s, a)


class HostExample:
    """Keep every Git operation on owner-created file endpoints in scratch."""

    def __init__(self, root, *, broker=BROKER, start="head-A", current="head-D", routes=("head-A", "head-B", "head-D")):
        programs = {name: shutil.which(name) for name in ("git", "sqlite3")}
        if not all(programs.values()):
            raise ValueError("host rerun needs Git and SQLite command-line programs; replay needs only Python")
        self.programs = {name: Path(path).resolve() for name, path in programs.items()}
        paths = [str(p.parent) for p in self.programs.values()]
        self.root, self.broker = root, broker
        self.start, self.current = start, current
        self.env = {
            "PATH": os.pathsep.join([*paths, os.defpath]), "HOME": str(root), "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0",
        }
        self.endpoints = {}
        for route in routes:
            repo = root / route
            repo.mkdir()
            self.git(repo, "init", "-q", "-b", "main")
            self.git(repo, "-c", "user.name=Local lab", "-c", "user.email=lab@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-q", "-m", route)
            self.endpoints[route] = (repo.as_uri(), self.git(repo, "rev-parse", "HEAD"))

    def call(self, program, at, *args):
        proc = subprocess.run([self.programs[program], *args], cwd=at, env=self.env,
                              capture_output=True, text=True, timeout=45, check=True)
        return proc.stdout.strip()

    def git(self, repo, *args):
        return self.call("git", repo, "-c", "core.hooksPath=" + os.devnull,
                         "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args)

    def sql(self, db, statement, readonly=False):
        return self.call("sqlite3", db.parent, "-init", os.devnull, "-bail", "-batch",
                         *(["-readonly", "-json"] if readonly else []), db, statement)

    def apply(self, role, place, payload):
        if payload not in self.endpoints:
            raise ValueError("received route outside the synthetic fixture")
        if role == "station":
            self.git(place, "config", "--local", "remote.origin.url", self.endpoints[payload][0])
            self.git(place, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "origin",
                     "+refs/heads/main:refs/remotes/origin/selected")
        else:
            value = payload.encode().hex()
            # The old schema silently ignores a repeated value, even though this transaction succeeds.
            self.sql(place, "BEGIN IMMEDIATE; INSERT OR IGNORE INTO events(route) "
                     "VALUES(CAST(X'%s' AS TEXT)); COMMIT;" % value)

    def sample(self, role, place):
        def stamp():
            if role == "audit":
                return fp(place)
            paths = [place / ".git/config", place / ".git/refs/remotes/origin/selected"]
            return sha256(canonical([fp(path) for path in paths])).hexdigest()

        def query():
            if role == "station":
                return self.git(place, "rev-parse", "refs/remotes/origin/selected^{commit}")
            rows = self.sql(place, "SELECT route FROM events ORDER BY event", readonly=True)
            return [row["route"] for row in json.loads(rows or "[]")]

        before = stamp()
        first, second = query(), query()
        if first != second or before != stamp():
            raise ValueError("readback changed or was not repeatable")
        return before, first

    def exercise(self, case):
        directory = self.root / case
        directory.mkdir()
        repo = directory / "station"
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.apply("station", repo, self.start)
        if case == "legacy-station":
            # The requested URL still says D, while Git actually fetches A.
            self.git(repo, "config", "--local",
                     "url." + self.endpoints[self.start][0] + ".insteadOf", self.endpoints[self.current][0])
        db = directory / "audit.db"
        suffix = " UNIQUE" if case == "legacy-audit" else ""
        self.sql(db, "PRAGMA journal_mode=DELETE; CREATE TABLE events("
                 "event INTEGER PRIMARY KEY, route TEXT NOT NULL" + suffix + ");")
        slots = {"station": repo, "audit": db}
        policy = {}
        for role, place in slots.items():
            app = self.programs["git" if role == "station" else "sqlite3"]
            identity = sha256(canonical([fp(__file__), fp(app), role])).hexdigest()
            baseline, observed = self.sample(role, place)
            before = self.endpoints[self.start][1] if role == "station" else []
            if observed != before:
                raise ValueError("different synthetic baseline")
            policy[role] = dict(observer=identity, baseline=baseline, before=before)
        policy["station"]["expected"] = self.endpoints[self.current][1]
        write(directory / "policy.json", policy)
        status, approved = cli("shared-app-plan", "--policy", directory / "policy.json",
                               "--out", directory / "request", broker=self.broker)
        if status != 0 or not approved["prepared"]:
            raise ValueError("broker did not qualify for app observations")
        pins = {}
        for role, place in slots.items():
            samples = []
            for entry in approved["steps"][role]:
                if entry["stage"] == "commit":
                    self.apply(role, place, entry["payload"])
                snapshot, value = self.sample(role, place)
                samples.append(dict(step=entry["step"], snapshot=snapshot, value=value))
            pins[role] = write(directory / (role + ".json"), dict(
                schema="qnx-shared-app/1", run=approved["app_run"], role=role,
                observer=policy[role]["observer"], samples=samples))
        return verify(directory, directory / "request/request.json", approved["app_run"],
                      pins["station"], pins["audit"], broker=self.broker)


def run_cases(args, evaluate):
    for case in CASES if args.case == "all" else (args.case,):
        status, result = evaluate(case)
        expected = CASES[case][0]
        expected_errors = {"legacy-station": {"station": [1]}, "legacy-audit": {"audit": [3]}}.get(case, {})
        if status != expected or result["errors"] != expected_errors:
            raise ValueError("unexpected decision or reason for " + case)
        print(case + ":", "QUALIFIED IN REHEARSAL" if status == 0 else "HOLD",
              "exit", status, "| effects:", json.dumps(result["errors"], sort_keys=True))
    return 0 if args.case == "all" else CASES[args.case][0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("all", *CASES), default="all")
    parser.add_argument("--rerun", action="store_true", help="run local Git and SQLite using the saved deliveries")
    args = parser.parse_args()
    try:
        if not args.rerun:
            print("ARCHIVED APPLICATION READBACKS | offline, no app or guest started")
            return run_cases(args, archived)
        status, broker = cli("check-shared")
        if status != 0 or broker["qualified"] != "journal-new-station":
            raise ValueError("saved broker receipt does not qualify")
        print("FRESH HOST APPLICATION READBACKS | saved QNX deliveries, no live MQTT and no QNX boot")
        with tempfile.TemporaryDirectory(prefix="rollout-apps-") as tmp:
            host = HostExample(Path(tmp))
            return run_cases(args, host.exercise)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("STOP: sample could not be checked:", exc, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
