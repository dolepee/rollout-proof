"""Recheck a stopped QNX backup and both apps, optionally rerunning stock host tools."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from readbacks import HostExample, ROOT, cli, verify

RECORDS = ROOT / "evidence/checkpoint"
EFFECTS = ROOT / "evidence/checkpoint-app"
SOURCE = ("--record", RECORDS / "source", "--receipt",
          "adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f",
          "--plan", "session-journal")
EMPTY = (*SOURCE, "--trial", RECORDS / "empty",
         "--run", "2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16",
         "--result", "d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf")
PENDING = (*SOURCE, "--trial", RECORDS / "pending",
           "--run", "e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66",
           "--result", "120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865")
# Independently saved when the observed result was closed.
CASES = {
    "healthy": (0, "4e3507487e08bea667c5f77ea3e48cbcd30476125ae5386c1fd1415e275b7c93",
                "0d67b014ce90427832dac21a0556051159cf4b7c036715f8539df754ecdc9778",
                "843773e491b66133639a88403773f8510d6fc92aee470f910cdc291a01644b87"),
    "legacy-audit": (2, "b02dff5268f14ca549bdde9373b776cedc42ca449eb7b9c94eb4b1a1c0b20c55",
                     "c8d0f622ca5b6ad5ea7f0e29574646f7c7466e5cac0abbb7e5519c39f751c32a",
                     "b01ac539c4ca881bf7c0ff5da947cc2c8cfce06ff721fd46702963b0df064821"),
}
STAGES = ("healthy", "pending-delivery", "legacy-audit")


def recorded(case):
    root = EFFECTS / case
    _, run, station, audit = CASES[case]
    return verify(root, root / "request.json", run, station, audit, broker=EMPTY)


def pending(root):
    unused = root / "app-must-not-exist"
    status, answer = cli("shared-app-plan", "--policy", root / "policy-must-not-be-read",
                         "--out", unused, broker=PENDING)
    if status != 2 or answer["qualified"] is not None or unused.exists() or set(answer["errors"]) != {"broker"}:
        raise ValueError("held broker must not prepare application observations")
    return status, answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerun", action="store_true", help="run host Git and SQLite on the recorded deliveries")
    parser.add_argument("--case", choices=("all", *STAGES), default="all")
    args = parser.parse_args()
    print("STOPPED LAB BACKUP + HOST READBACKS | " +
          ("new host observations" if args.rerun else "offline app receipts") + "; no QNX boot or live MQTT")
    try:
        with tempfile.TemporaryDirectory(prefix="rollout-owned-apps-") as tmp:
            root = Path(tmp)
            host = None
            for case in STAGES if args.case == "all" else (args.case,):
                if case == "pending-delivery":
                    status, _ = pending(root)
                    print("pending-delivery: HOLD exit 2 | broker refused app preparation")
                    continue
                if args.rerun:
                    # Check the exact requested backup receipt before starting host applications.
                    if host is None:
                        state, result = cli("check-shared", broker=EMPTY)
                        if state != 0 or result["qualified"] != "session-journal":
                            raise ValueError("owned checkpoint did not qualify for host app observations")
                        host = HostExample(root, broker=EMPTY, start="folio", current="pocket",
                                           routes=("folio", "pocket"))
                    status, result = host.exercise(case)
                else:
                    status, result = recorded(case)
                expected = CASES[case][0]
                failures = {} if case == "healthy" else {"audit": [2, 3]}
                if status != expected or result["errors"] != failures:
                    raise ValueError("unexpected effect for " + case)
                print(case + ":", "QUALIFIED IN REHEARSAL" if status == 0 else "HOLD",
                      "exit", status, "| effects:", json.dumps(result["errors"], sort_keys=True))
        return 0 if args.case in ("all", "healthy") else 2
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print("STOP: unable to check owned checkpoint app path:", exc, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
