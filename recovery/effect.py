"""Bound a trusted, operator-run file check to actual recorded durable deliveries.

No command, module name or path is loaded from a policy or receipt. Only the
separately launched operator driver calls observe(). Verification is data only.
"""
import re
import secrets
import tempfile
from pathlib import Path

from . import gate, returning
from .contract import digest, encoded, exact, need, parse, pin, read
from .engine import save

LIMIT = 1024 * 1024
OUTPUT = 4096
SCHEMA = "qnx-app/1"
ARTIFACTS = ("application", "driver", "check", "cache")
PLANS = returning.PLANS


def file_bytes(path, limit=LIMIT):
    return read(Path(path), limit)


def artifact(path, name):
    limit = OUTPUT if name in ("before", "expected") else (LIMIT if name == "cache" else 64 * LIMIT)
    return digest(file_bytes(path, limit))


def profile(version, **paths):
    need(type(version) is str and re.fullmatch(r"[a-zA-Z0-9._/+:-]{1,64}", version),
         "choose an application version label of 1..64 simple characters")
    return dict(version=version, **{name: artifact(path, name) for name, path in paths.items()})


def broker(record, receipt, plan):
    need(plan in PLANS, "use an exact returning-client gate")
    _, rows, _, _ = gate.verify(record, receipt, plan)
    need(all(row.get("backup_probe") for row in rows.values()), "use qnx-return/2 with a witnessed queue")
    return rows


def streams(rows):
    return {plan: rows[plan]["returning"]["delivered"] for plan in PLANS}


def prepare(args):
    rows = broker(args.record, args.receipt, args.plan)
    policy = profile(args.version, **{k: getattr(args, k) for k in (*ARTIFACTS, "before", "expected")})
    task = dict(schema=SCHEMA, nonce=secrets.token_hex(32), gate=args.receipt, requested=args.plan,
                policy=policy, streams=streams(rows))
    raw = encoded(task) + b"\n"
    need(not args.out.resolve().is_relative_to(args.record.resolve()), "keep app files outside the broker record")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(args.out / "request.json", raw)
    print("PREPARED ONLY | verified gate:", args.receipt, "| requested:", args.plan)
    client = rows[args.plan]["returning"]
    print("Client and exact topic:", client["client_id"], client["topic"])
    print("Operator policy:", encoded(policy).decode())
    print("Policy SHA256:", digest(encoded(policy)))
    print("Run SHA256:", digest(raw))
    print("Review the policy, then launch your own trusted driver separately. No application has run.")
    return 0


def read_request(directory, expected, closed=False):
    names = {"request.json", "result.json"} if closed else {"request.json"}
    need(directory.is_dir() and not directory.is_symlink() and {p.name for p in directory.iterdir()} == names,
         "missing, reused or unexpected app trial files")
    raw = read(directory / "request.json", 131072)
    need(pin(expected) and digest(raw) == expected, "different application run or policy")
    task = parse(raw)
    exact(task, "schema nonce gate requested policy streams")
    need(task["schema"] == SCHEMA and pin(task["nonce"]) and pin(task["gate"]) and task["requested"] in PLANS,
         "invalid application request")
    policy = task["policy"]
    exact(policy, "version application driver check cache before expected")
    profile(policy["version"])
    need(all(pin(v) for k, v in policy.items() if k != "version"), "invalid application identity or expectation")
    exact(task["streams"], " ".join(PLANS))
    for plan, values in task["streams"].items():
        need(type(values) is list and (len(values) == 0 if plan == "logical-latest" else 1 <= len(values) <= 16)
             and all(type(v) is str and v.isprintable() and 0 < len(v.encode()) <= 512 for v in values),
             "unsupported or incomplete application trace")
    return task


def transitions(values):
    # Explicitly observe the original file, each committed update, and a final reopen.
    return [("before", None)] + [("apply", value.encode()) for value in values] + [("reopen", None)]


def link(run, plan, pos, previous, step, payload, sample):
    return digest(encoded([run, plan, pos, previous, step, digest(payload) if payload is not None else None, sample]))


def stable_file(path):
    need(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
         and list(path.parent.iterdir()) == [path], "need a single closed regular state file, no sidecars")
    meta = path.stat()
    return digest(file_bytes(path)), meta.st_dev, meta.st_ino, meta.st_ctime_ns, meta.st_mtime_ns


def sample(path, inspect):
    fingerprint = stable_file(path)
    values = []
    for _ in range(2):
        value = inspect(path)
        need(type(value) is bytes and 0 < len(value) <= OUTPUT, "empty or oversized application readback")
        need(stable_file(path) == fingerprint, "readback changed application state")
        values.append(value)
    need(values[0] == values[1], "inconsistent application readbacks")
    return dict(state=fingerprint[0], output=values[0].hex(), confirm=digest(values[1]))


def observe(directory, run, *, application, driver, check, cache, apply, inspect):
    """Call from your own reviewed driver only. This is not a sandbox.

    apply(path, payload_bytes) must synchronously commit and return None.
    inspect(path) must reopen read-only and return deterministic bytes.
    """
    directory = Path(directory)
    task = read_request(directory, run)
    policy = task["policy"]
    paths = dict(application=application, driver=driver, check=check, cache=cache)

    def reopen():
        for name, path in paths.items():
            need(artifact(path, name) == policy[name], "different approved " + name)

    reopen()
    seed = file_bytes(cache)
    need(digest(seed) == policy["cache"], "changed initial state")
    observations = {}
    for plan in PLANS:
        values = task["streams"][plan]
        if not values:  # No subscription: never fabricate an invocation.
            continue
        rows, previous = [], run
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            save(state, seed)
            for pos, (step, payload) in enumerate(transitions(values)):
                if payload is not None:
                    need(apply(state, payload) is None, "application must commit or raise an error")
                reading = sample(state, inspect)
                if step == "before":
                    need(reading["state"] == policy["cache"] and reading["confirm"] == policy["before"],
                         "application baseline differs from approval")
                previous = link(run, plan, pos, previous, step, payload, reading)
                rows.append(dict(reading, binding=previous))
        observations[plan] = rows
    reopen()
    need(read_request(directory, run) == task, "request changed during observation")
    result = dict(schema=SCHEMA, run=run, observations=observations)
    assess(task, run, result)  # Never seal contradictory or incomplete observations.
    raw = encoded(result) + b"\n"
    save(directory / "result.json", raw)
    return digest(raw)


def assess(task, run, result):
    """Reject broken evidence before evaluating any possibly valid but stale app state."""
    exact(result, "schema run observations")
    need(result["schema"] == SCHEMA and result["run"] == run, "observations belong to another run")
    observed, policy = result["observations"], task["policy"]
    exact(observed, "session-journal session-latest")
    seen, outcome = {}, {}
    for plan, values in task["streams"].items():
        if not values:
            outcome[plan] = dict(status="NOT RUN", mismatches=[], saved_sha256=[])
            continue
        rows, steps = observed[plan], transitions(values)
        need(type(rows) is list and len(rows) == len(steps), "incomplete or extra application observations")
        previous, wrong, last = run, [], None
        for pos, (row, (step, payload)) in enumerate(zip(rows, steps)):
            exact(row, "state output confirm binding")
            value, state = row["output"], row["state"]
            need(pin(state) and type(value) is str and 2 <= len(value) <= OUTPUT * 2
                 and re.fullmatch(r"(?:[0-9a-f]{2})+", value), "invalid application observation")
            identity = digest(bytes.fromhex(value))
            need(identity == row["confirm"] == seen.setdefault(state, identity),
                 "contradictory readback for the same state")
            reading = dict(state=state, output=value, confirm=identity)
            previous = link(run, plan, pos, previous, step, payload, reading)
            need(row["binding"] == previous, "incorrect observation run, order, plan or payload")
            if step == "before":
                need(state == policy["cache"] and identity == policy["before"], "wrong application baseline")
            elif step == "reopen":
                need(last == reading, "different state after reopening")
            elif identity != policy["expected"]:
                wrong.append(pos)
            last = reading
        outcome[plan] = dict(status="HOLD" if wrong else "MATCH", mismatches=wrong,
                             saved_sha256=[row["confirm"] for row in rows[1:-1]],
                             final_match=last["confirm"] == policy["expected"])
    return outcome


def verify(args):
    rows = broker(args.record, args.receipt, args.plan)
    task = read_request(args.trial, args.run, closed=True)
    need(task["gate"] == args.receipt and task["requested"] == args.plan and task["streams"] == streams(rows),
         "the pinned run does not match the verified gate, requested plan and QNX deliveries")
    raw = read(args.trial / "result.json", LIMIT)
    need(pin(args.result) and digest(raw) == args.result, "application result differs from saved SHA256")
    effects = assess(task, args.run, parse(raw))
    for plan, row in rows.items():
        effects[plan]["delivery_gate"] = "HOLD" if row["errors"] else "PASS"
    requested = effects[args.plan]
    status = 0 if requested["delivery_gate"] == "PASS" and requested["status"] == "MATCH" else 2
    if args.json:
        import json
        print(json.dumps(dict(status=status, requested=args.plan, policy=task["policy"], observations=effects,
                              qualified=args.plan if status == 0 else None, deployment=False), sort_keys=True))
    else:
        print("RECORDED QNX DELIVERY + OPERATOR FILE CHECK |", task["policy"]["version"])
        for plan in PLANS:
            item = effects[plan]
            detail = (" | mismatch after delivery " + ", ".join(map(str, item["mismatches"]))
                      if item["mismatches"] else "")
            if item["mismatches"]:
                detail += " | last output " + ("matched" if item["final_match"] else "still differs")
            print("  %s | delivery %s | saved output %s%s" %
                  (plan, item["delivery_gate"], item["status"], detail))
        print("Requested:", args.plan, "|", "HOLD (exit 2)" if status else "QUALIFIED IN REHEARSAL (exit 0)")
        print("Operator-supplied replay, not proof of a live device, native app or deployment.")
    return status
