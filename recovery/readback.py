"""Bounded read-only stock adapters for independently operated host apps.

This module observes private lab snapshots only. It neither launches an app
nor passes data to an app. No command, program or SQL comes from a profile.
"""
from contextlib import nullcontext
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from . import shared, shared_app
from .contract import digest, encoded, exact, need, parse, pin, read
from .diagnostics import capture_interruptions
from .engine import save

PROFILE = "qnx-readback-profile/1"
LIMIT = 1024 * 1024
ROWS = 32
SIDECARS = ("-wal", "-shm", "-journal")


def identifier(name):
    need(type(name) is str and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,39}", name)
         and not name.lower().startswith("sqlite_"), "use simple SQLite table and column names")
    return '"' + name + '"'


def roles(profile, *, require_baseline=True):
    exact(profile, "schema station audit")
    need(profile["schema"] == PROFILE, "unsupported stock readback profile")
    for role in shared_app.ROLES:
        cfg = profile[role]
        fields = "read before expected" if role == "station" else "read before"
        exact(cfg, fields + (" baseline" if require_baseline else ""))
        if require_baseline:
            need(pin(cfg["baseline"]), "provide the independently approved starting state SHA256")
        shared_app.value(role, cfg["before"])
        if role == "station":
            shared_app.value(role, cfg["expected"])
        else:
            need(len(cfg["before"]) <= 16, "audit starting prefix needs at most 16 values")
        spec = cfg["read"]
        need(type(spec) is dict, "choose a stock readback adapter")
        kind = spec.get("kind")
        if role == "station" and kind == "text":
            exact(spec, "kind")
        elif role == "station" and kind == "json-field":
            exact(spec, "kind keys")
            keys = spec["keys"]
            need(type(keys) is list and 1 <= len(keys) <= 8 and all(
                type(k) is str and k.isprintable() and 1 <= len(k.encode()) <= 64 for k in keys),
                "use 1 to 8 object field names for a JSON readback")
        elif (role, kind) in (("station", "sqlite-value"), ("audit", "sqlite-rows")):
            exact(spec, "kind table column order")
            for key in ("table", "column", "order"):
                identifier(spec[key])
            need(spec["column"].lower() != spec["order"].lower(),
                 "the text value and the integer row ID must be different columns")
        else:
            raise ValueError("unsupported built-in adapter; use independently pinned readback exports")
    return profile


def state_paths(args):
    paths = dict(station=args.station_state, audit=args.audit_state)
    need(all(p is not None and p.is_file() and not p.is_symlink() for p in paths.values()),
         "supply two existing regular, non-symlink app state files")
    need(not paths["station"].samefile(paths["audit"]), "use separate station and audit state files")
    return paths


def same_meta(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def snapshot(path, sqlite=False, *, limit=LIMIT):
    def closed():
        if sqlite:
            need(not any(os.path.lexists(str(path) + s) for s in SIDECARS),
                 "SQLite sidecar present: stop the writer and use a closed rollback-journal snapshot")
    closed()
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        start = os.fstat(f.fileno())
        need(stat.S_ISREG(start.st_mode) and 0 < start.st_size <= limit, "unsupported or oversized app state file")
        raw = f.read(limit + 1)
        need(len(raw) == start.st_size and same_meta(os.fstat(f.fileno())) == same_meta(start)
             and same_meta(path.stat(follow_symlinks=False)) == same_meta(start),
             "app state changed during readback")
    closed()
    return raw


def sqlite_value(raw, spec):
    try:
        import sqlite3
    except ImportError as exc:
        raise ValueError("this Python lacks sqlite3; use an independently pinned readback export") from exc
    need(raw.startswith(b"SQLite format 3\0") and raw[18:20] == b"\1\1",
         "expected a closed SQLite rollback-journal database, not WAL")
    table, col, order = (identifier(spec[k]) for k in ("table", "column", "order"))
    # The engine sees only a disposable, bounded snapshot. It never opens the
    # operator database or its sidecars, and it gets no user-supplied SQL.
    with tempfile.TemporaryDirectory(prefix="rollout-readback-") as tmp:
        copy = Path(tmp) / "state.sqlite"
        save(copy, raw)
        db = None
        try:
            db = sqlite3.connect(copy.as_uri() + "?mode=ro&immutable=1", uri=True)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            budget = 100
            def progress():
                nonlocal budget
                budget -= 1
                return int(budget <= 0)
            db.set_progress_handler(progress, 1000)
            tables = [r for r in db.execute("PRAGMA main.table_list") if r[:2] == ("main", spec["table"])]
            need(len(tables) == 1 and tables[0][2] == "table",
                 "SQLite reader needs one ordinary main-schema table; views and virtual tables are unsupported")
            cols = {row[1]: row for row in db.execute("PRAGMA main.table_xinfo(" + table + ")")}
            pk = [row[1] for row in cols.values() if row[5]]
            need(spec["order"] in cols and pk == [spec["order"]] and
                 cols[spec["order"]][2].upper() == "INTEGER" and
                 spec["column"] in cols and cols[spec["column"]][6] == 0,
                 "choose an ordinary value column and its single INTEGER PRIMARY KEY order column")
            def authorizer(action, first, second, database, source):
                allow = (action == sqlite3.SQLITE_SELECT or
                         (action == sqlite3.SQLITE_READ and database == "main" and source is None and
                          first == spec["table"] and second in (spec["column"], spec["order"])))
                return sqlite3.SQLITE_OK if allow else sqlite3.SQLITE_DENY
            db.set_authorizer(authorizer)
            rows = db.execute("SELECT " + order + "," + col + " FROM main." + table +
                              " ORDER BY " + order + " LIMIT " + str(ROWS + 1)).fetchall()
            need(len(rows) <= ROWS and all(type(k) is int and type(v) is str for k, v in rows)
                 and all(a[0] < b[0] for a, b in zip(rows, rows[1:])),
                 "SQLite readback needs at most 32 text rows with distinct integer positions")
            if spec["kind"] == "sqlite-value":
                need(len(rows) == 1, "SQLite station state must contain exactly one selected row")
                return rows[0][1]
            return [v for _, v in rows]
        except sqlite3.Error as exc:
            raise ValueError("SQLite read-only adapter stopped: " + str(exc)) from exc
        finally:
            if db is not None:
                db.close()


def sample(path, role, spec):
    sqlite = spec["kind"].startswith("sqlite-")
    raw = snapshot(path, sqlite)
    if sqlite:
        observed = sqlite_value(raw, spec)
    elif spec["kind"] == "text":
        text = raw.decode("utf-8")
        observed = text[:-2] if text.endswith("\r\n") else text.removesuffix("\n")
    else:
        observed = parse(raw)
        for key in spec["keys"]:
            need(type(observed) is dict and key in observed, "JSON field absent in station state")
            observed = observed[key]
    need(snapshot(path, sqlite) == raw, "app state changed across read-only observation")
    return dict(snapshot=digest(raw), value=shared_app.value(role, observed))


def profile_and_paths(args):
    return roles(parse(read(args.readback_profile, 16384))), state_paths(args)


def identity(role, cfg):
    return digest(encoded([PROFILE, role, cfg["read"]]))


def prepare_policy(args):
    profile_path = getattr(args, "readback_profile", None)
    if profile_path is None:
        need(not getattr(args, "station_state", None) and not getattr(args, "audit_state", None),
             "use app state paths only with a stock readback profile")
        return parse(read(args.policy, 65536))
    profile, paths = profile_and_paths(args)
    return observed_policy(profile, paths)


def observed_policy(profile, paths, *, require_baseline=True):
    policy = {}
    for role in shared_app.ROLES:
        cfg = profile[role]
        current = sample(paths[role], role, cfg["read"])
        need(current["value"] == cfg["before"] and
             (not require_baseline or current["snapshot"] == cfg["baseline"]),
             "initial " + role + " state differs from your approved snapshot or declared starting value")
        policy[role] = dict(observer=identity(role, cfg), baseline=current["snapshot"], before=cfg["before"])
        if role == "station":
            policy[role]["expected"] = cfg["expected"]
    return policy


def initial(task, run, profile, paths):
    samples = {}
    steps = {role: shared_app.checkpoints(task, run, role) for role in shared_app.ROLES}
    for role in shared_app.ROLES:
        cfg, policy = profile[role], task["policy"][role]
        need(identity(role, cfg) == policy["observer"] and cfg["baseline"] == policy["baseline"]
             and cfg["before"] == policy["before"]
             and (role != "station" or cfg["expected"] == policy["expected"]),
             "readback profile differs from the approved observer or expectation")
    for role in shared_app.ROLES:
        cfg, policy = profile[role], task["policy"][role]
        first = sample(paths[role], role, cfg["read"])
        need(first["snapshot"] == policy["baseline"] and first["value"] == policy["before"],
             "wrong starting app state; do not reuse a completed app state as the baseline")
        samples[role] = [dict(step=steps[role][0]["step"], **first)]
    return samples, steps


def observe(task, run, profile, paths, prepared, runner=None):
    samples, steps = prepared
    print(("LOCAL LAB REPLAY | trusted CLI on disposable host state copies" if runner else
           "READ ONLY | this tool does not start either app or send any update"), file=sys.stderr, flush=True)
    for role in shared_app.ROLES:
        for n, step in enumerate(steps[role][1:-1], 1):
            print("%s commit %d: %s" % (role, n, json_quote(step["payload"])), file=sys.stderr, flush=True)
            extra = {}
            if runner:
                extra["exit_status"] = runner.apply(role, step["payload"])
            else:
                print("Apply that recorded payload using the existing lab app. Close its state, then type OBSERVE:",
                      file=sys.stderr, flush=True)
                try:
                    answer = input()
                except EOFError:
                    raise ValueError("app observations incomplete") from None
                need(answer == "OBSERVE", "app observation not confirmed")
            samples[role].append(dict(step=step["step"], **sample(paths[role], role, profile[role]["read"]), **extra))
    records = {}
    for role in shared_app.ROLES:
        samples[role].append(dict(step=steps[role][-1]["step"], **sample(paths[role], role, profile[role]["read"])))
        records[role] = dict(schema=task["schema"], run=run, role=role,
                             observer=task["policy"][role]["observer"], samples=samples[role])
        shared_app.assess(task, run, role, records[role])
    return records


def record(args):
    broker, blocked = shared_app.context(args)
    if blocked:
        return broker, None
    task = shared_app.pinned(args.app_request, args.app_run)
    shared_app.scope(task)
    need(task["broker"] == broker, "application request belongs to a different broker plan, receipt or checkpoint")
    unattended = shared_app.is_local(task)
    from .hostapp import MAX_TIMEOUT, app_arguments, preflight, trial
    timeout = getattr(args, "app_timeout_seconds", None)
    need(timeout is None or (unattended and type(timeout) is int and 1 <= timeout <= MAX_TIMEOUT),
         "--app-timeout-seconds requires a separately approved trusted local app execution")
    app, by_role = app_arguments(args)
    need(any(v is not None for v in (app, *by_role.values())) == unattended,
         "supply trusted local entry points only for their separately approved unattended run")
    need((getattr(args, "invocation_profile", None) is not None) ==
         (task["schema"] == shared_app.PROFILED_SCHEMA),
         "supply an invocation profile only for its separately approved profiled run")
    app_inputs = preflight(args, task) if unattended else None
    profile, paths = profile_and_paths(args)
    root = args.out
    need(all(not root.resolve().is_relative_to(p.resolve()) for p in
             (args.trial, args.record, args.app_request.parent)),
         "keep observations outside the approved app, source and broker records")
    approved_baseline = initial(task, args.app_run, profile, paths)
    session = trial(app_inputs, task, paths, profile, timeout) if unattended else nullcontext()
    with session as runner:
        active = runner.states if runner else paths
        prepared = initial(task, args.app_run, profile, active) if runner else approved_baseline
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        with capture_interruptions(getattr(args, "interruption_dir", root), "host", "app-readback"):
            records = observe(task, args.app_run, profile, active, prepared, runner)
    need(profile_and_paths(args) == (profile, paths) and shared_app.pinned(args.app_request, args.app_run) == task,
         "profile or application approval changed during observation")
    final_broker, held = shared_app.context(args)
    need(final_broker == broker and not held, "broker approval changed during observation")
    receipts = {}
    for role in shared_app.ROLES:
        raw = shared.canonical(records[role])
        save(root/(role + ".json"), raw)
        receipts[role] = digest(raw)
    result = dict(recorded=True, app_run=args.app_run, receipts=receipts, deployment=False)
    if unattended:
        result["host_runner"] = task["runner"]
    return broker, result


def capture(args):
    broker, result = record(args)
    if result is None:
        return shared_app.report(args, broker, 2, {"broker": "requested broker plan held; no observations captured"})
    if args.json:
        print(json_quote(result))
    else:
        print("RECORDED ONLY | run check-shared-app for the decision")
        for role in shared_app.ROLES:
            print(role.title() + " readback SHA256:", result["receipts"][role])
    return 0


def json_quote(value):
    # JSON bounds the terminal rendering to explicit printable escapes.
    return encoded(value).decode()
