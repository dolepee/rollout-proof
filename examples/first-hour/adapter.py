#!/usr/bin/env python3
"""Copyable host-only adapter: model a writer and storage release in scratch."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

COMPONENTS = ("store", "writer")
LABEL = "training-label-01\n"


def check(root):
    # Reopen the actual files after each transition; do not infer a good
    # readback from successful file replacement or the final state alone.
    store = int((root / "store").read_text(encoding="ascii"))
    writer = int((root / "writer").read_text(encoding="ascii"))
    label = (root / "label").read_text(encoding="ascii")
    return int(writer <= store and label == LABEL)


def replace(path, new_version):
    staged = path.with_suffix(".next")
    staged.write_text(f"{new_version}\n", encoding="ascii")
    staged.replace(path)


def main():
    args = sys.argv[1:]
    if (len(args) != 3 or args[0] not in ("upgrade", "rollback")
            or set(args[1:]) != set(COMPONENTS)):
        print("Expected upgrade|rollback followed by store and writer once each.", file=sys.stderr)
        return 1
    start, end = (1, 2) if args[0] == "upgrade" else (2, 1)
    with TemporaryDirectory(prefix="rp-training-") as scratch:
        root = Path(scratch)
        (root / "label").write_text(LABEL, encoding="ascii")
        for component in COMPONENTS:
            replace(root / component, start)
        print(f"0 label_visible {check(root)}")
        for step, component in enumerate(args[1:], 1):
            replace(root / component, end)
            print(f"{step} label_visible {check(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
