"""Opt-in, metadata-only hints from explicitly selected closed lab state."""
import json
import re

from . import readback, shared_app
from .contract import need, parse, pin

EVIDENCE = ("record", "trial", "plan", "receipt", "run", "result")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
MAX_HINTS = 16
MAX_FIELDS = 128
MAX_TABLE_ROWS = 64
MAGIC = b"SQLite format 3\0"


def simple_sql_name(name):
    try:
        return readback.identifier(name)
    except ValueError:
        return None


def json_shape(raw):
    try:
        root = parse(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("expected a closed JSON object or one-line UTF-8 station file") from None
    need(type(root) is dict, "stock JSON readback selects fields in an object, not an array")
    remaining = MAX_FIELDS
    hints = []
    limited = False

    def walk(obj, keys):
        nonlocal remaining, limited
        if len(keys) == 8:
            limited = True
            return
        for key, value in obj.items():
            if remaining == 0 or len(hints) == MAX_HINTS:
                limited = True
                break
            remaining -= 1
            if not NAME.fullmatch(key):
                limited = True
                continue
            path = keys + [key]
            if type(value) is str:
                hints.append({"kind": "json-field", "keys": path})
            elif type(value) is dict:
                walk(value, path)

    walk(root, [])
    return {"format": "json", "reader_hints": hints, "limited": limited}


def sqlite_shape(path, raw, role):
    try:
        import sqlite3
    except ImportError:
        raise ValueError("this Python lacks SQLite; inspect your approved schema separately") from None
    need(raw.startswith(MAGIC) and raw[18:20] == b"\1\1",
         "use a closed SQLite rollback-journal snapshot, not WAL")
    tables = []
    limited = False
    try:
        # Only the explicitly selected copy is opened. No second SQLite file
        # is made, and no rows, defaults, SQL definitions or values are queried.
        from contextlib import closing
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")

            def authorizer(action, name, argument, database, source):
                metadata = (action == sqlite3.SQLITE_PRAGMA and database == "main" and source is None
                            and ((name == "table_list" and argument is None) or
                                 (name == "table_xinfo" and simple_sql_name(argument))))
                return sqlite3.SQLITE_OK if metadata else sqlite3.SQLITE_DENY

            db.set_authorizer(authorizer)
            budget = 100

            def progress():
                nonlocal budget
                budget -= 1
                return int(budget <= 0)

            db.set_progress_handler(progress, 1000)
            table_rows = db.execute("PRAGMA main.table_list").fetchmany(MAX_TABLE_ROWS + 1)
            need(table_rows, "SQLite schema inspection requires table_list support")
            limited = len(table_rows) > MAX_TABLE_ROWS
            for schema, name, kind, *_ in table_rows[:MAX_TABLE_ROWS]:
                quoted = simple_sql_name(name)
                if schema != "main" or kind != "table" or not quoted:
                    continue
                if len(tables) == MAX_HINTS:
                    limited = True
                    break
                meta = db.execute("PRAGMA main.table_xinfo(" + quoted + ")").fetchmany(MAX_FIELDS + 1)
                if len(meta) > MAX_FIELDS:
                    limited = True
                    continue
                primary = [c for c in meta if c[5]]
                order = primary[0][1] if len(primary) == 1 and primary[0][2].upper() == "INTEGER" else None
                if order is not None and not simple_sql_name(order):
                    order = None
                cols = [
                    {"name": c[1],
                     "declared_text": any(part in c[2].upper() for part in ("CHAR", "CLOB", "TEXT"))}
                    for c in meta if not c[6] and c[1] != order and simple_sql_name(c[1])
                ]
                limited |= len(cols) > MAX_HINTS
                tables.append({"table": name, "integer_primary_key": order, "columns": cols[:MAX_HINTS]})
    except sqlite3.Error:
        raise ValueError("could not inspect closed SQLite schema; use a compatible read-only snapshot") from None
    need(readback.snapshot(path, sqlite=True) == raw, "SQLite copy changed during schema inspection")
    kind = "sqlite-value" if role == "station" else "sqlite-rows"
    hints = [{"kind": kind, "table": t["table"], "column": c["name"], "order": t["integer_primary_key"]}
             for t in tables if t["integer_primary_key"] for c in t["columns"] if c["declared_text"]]
    return {"format": "sqlite", "reader_kind": kind, "tables": tables,
            "reader_hints": hints[:MAX_HINTS], "limited": limited or len(hints) > MAX_HINTS}


def shape(path, role):
    try:
        raw = readback.snapshot(path, sqlite=(role == "audit"))
        if raw.startswith(MAGIC):
            if role == "station":
                need(readback.snapshot(path, sqlite=True) == raw, "SQLite copy changed during schema inspection")
            return sqlite_shape(path, raw, role)
        need(role == "station", "stock audit readback requires a closed SQLite copy")
        if raw.lstrip().startswith((b"{", b"[")):
            return json_shape(raw)
        text = raw.decode("utf-8")
        line = text[:-2] if text.endswith("\r\n") else text.removesuffix("\n")
        need(0 < len(line.encode("utf-8")) <= 512 and line.isprintable(),
             "stock text readback needs one nonempty printable UTF-8 line of at most 512 bytes")
        return {"format": "text", "reader_hints": [{"kind": "text"}]}
    except OSError:
        raise ValueError("could not open the explicitly supplied regular " + role + " state copy") from None
    except UnicodeError:
        raise ValueError("unsupported " + role + " state format; use closed JSON, text or SQLite as documented") from None


def run(args):
    provided = {name for name in EVIDENCE if getattr(args, name) is not None}
    missing = [name for name in EVIDENCE if name not in provided]
    need(not provided or not missing,
         "broker check needs all six independently saved inputs; missing " +
         ", ".join("--" + name for name in missing))
    paths = {role: getattr(args, role + "_state") for role in shared_app.ROLES
             if getattr(args, role + "_state") is not None}
    need(provided or paths, "supply an explicit closed state copy, or all six independent broker inputs")
    broker = None
    if provided:
        need(all(pin(getattr(args, name)) for name in ("receipt", "run", "result")),
             "provide the original source receipt, run and result SHA256s saved outside the evidence")
        try:
            data, blocked = shared_app.context(args)
        except (ValueError, OSError, KeyError, TypeError, IndexError, RecursionError):
            raise ValueError("could not verify the approved broker recording; check the exact source directory, "
                             "trial and plan against your saved source receipt, run and result SHA256s. "
                             "Use check-shared with the same six inputs for details; do not replace pins with file hashes.") from None
        broker = {"plan": data["plan"], "receipt": data["source"], "run": data["run"],
                  "result": data["result"], "qualified": not blocked}
        if blocked:
            if args.json:
                print(json.dumps({"status": 2, "broker": broker, "schema_hints": {}}, sort_keys=True))
            else:
                print("HOLD (exit 2): the requested broker plan did not qualify; no app state opened.")
            return 2
    hints = {role: shape(path, role) for role, path in paths.items()}
    if args.json:
        print(json.dumps({"status": 0, "broker": broker, "schema_hints": hints}, sort_keys=True))
    else:
        print("INSPECTION ONLY | no approval, app execution or saved values")
        if broker:
            print("Verified broker evidence for the exact requested plan:", broker["plan"])
            print("Reuse the same --record, --trial, --plan, --receipt, --run and --result for guided rehearsal.")
        else:
            print("No broker evidence checked. Use the original independently saved source receipt, run and result.")
        for role, hint in hints.items():
            print(role + ":", json.dumps(hint, sort_keys=True))
        print("Copy only a supported reader shape into the job. Declare before and expected independently.")
        if any(hint["format"] == "sqlite" for hint in hints.values()):
            print("SQLite hints describe declared schema only; value types and row counts were not inspected.")
    return 0
