"""Trusted local operator example. Never import application code from a recording."""
import argparse
import configparser
from pathlib import Path
import runpy
import subprocess
import sys

from recovery import handoff
from recovery.contract import digest, need, read


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("trial", "record", "image", "cache-a", "cache-b"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    app = Path(__file__).with_name("station-check.py")
    approved = handoff.request(args.trial, args.run)["files"]
    need(digest(read(app)) == approved["application"] == approved["check"],
         "station code differs from the reviewed file")
    station = runpy.run_path(str(app))
    pin = handoff.observe(**vars(args), driver=__file__, application=app, check=app,
                          apply=station["commit"], inspect=station["inspect"])
    print("Result SHA256:", pin)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, IndexError, RecursionError, OverflowError,
            configparser.Error, subprocess.SubprocessError) as exc:
        print("STOP: no result:", exc, file=sys.stderr)
        sys.exit(3)
