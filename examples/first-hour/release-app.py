#!/usr/bin/env python3
"""Synthetic closed-state CLI to copy when adapting one's own host app."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    seed = modes.add_parser("seed", help="create synthetic inputs in a new directory")
    seed.add_argument("folder", type=Path)
    seed.add_argument("--legacy-dedupe", action="store_true")
    show = modes.add_parser("show")
    show.add_argument("--board", required=True, type=Path)
    show.add_argument("rack")
    remember = modes.add_parser("remember")
    remember.add_argument("--ledger", required=True, type=Path)
    remember.add_argument("rack")
    args = parser.parse_args()
    if args.mode == "seed":
        args.folder.mkdir(mode=0o700, exist_ok=False)
        (args.folder / "board.json").write_text('{"rack":"closed"}\n', encoding="utf-8")
        # The negative control models an old schema that accepts a command
        # but does not retain a second event with the same payload.
        with closing(sqlite3.connect(args.folder / "ledger.sqlite")) as db, db:
            column = "TEXT NOT NULL UNIQUE" if args.legacy_dedupe else "TEXT NOT NULL"
            db.execute(f"CREATE TABLE rack_events(id INTEGER PRIMARY KEY, rack {column})")
            db.execute("INSERT INTO rack_events(rack) VALUES (?)", ("opening",))
    elif args.mode == "show":
        with args.board.open("r+", encoding="utf-8") as stream:
            state = json.load(stream)
            state["rack"] = args.rack
            stream.seek(0)
            json.dump(state, stream)
            stream.truncate()
    else:
        uri = args.ledger.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("INSERT OR IGNORE INTO rack_events(rack) VALUES (?)", (args.rack,))


if __name__ == "__main__":
    main()
