"""Example of an operator-run, one-file driver. Review before running.

This uses Python's INI reader, a synthetic setting and no device. An operator
with an existing app supplies their own commit and read-only query instead.
"""
import configparser
from pathlib import Path
import re
import sys

from recovery.effect import observe


def settings(path):
    data = configparser.ConfigParser(interpolation=None)
    data.read_string(path.read_text(encoding="utf-8"))
    return data


def commit(path, payload):
    if not re.fullmatch(rb"[a-zA-Z0-9._-]{1,64}", payload):
        raise ValueError("unsupported route")
    config = settings(path)
    config["station"]["route"] = payload.decode("ascii")
    with path.open("w", encoding="utf-8") as out:
        config.write(out)


def inspect(path):
    station = settings(path)["station"]
    return (station["route"] + "," + station["lang"] + "\n").encode("utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: station-check.py TRIAL RUN_SHA256 CACHE")
    # All three functions are co-located in this example only.
    try:
        result = observe(Path(sys.argv[1]), sys.argv[2], application=__file__, driver=__file__,
                         check=__file__, cache=Path(sys.argv[3]), apply=commit, inspect=inspect)
    except (ValueError, OSError, KeyError, configparser.Error) as exc:
        print("STOP: no application result:", exc, file=sys.stderr)
        sys.exit(3)
    print("Result SHA256:", result)
