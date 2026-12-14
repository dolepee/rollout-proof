"""Compare two subscriber obligations for one retained setting in a disposable lab."""
from types import SimpleNamespace
import json
import os
import re
import secrets

from . import guest, imported, publisher, returning
from .contract import OLD, digest, encoded, exact, need, parse, pin, read
from .engine import save

SCHEMA = "qnx-shared/1"
STATION = "qnx-shared-station/1"
AUDIT = "qnx-shared-audit/1"
PLANS = ("session-journal", "session-latest", "journal-new-station")
REPLACEMENT = PLANS[-1]
SCOPE = ("gateway", "release", "base", "tip", "topic")
RECORD_LIMIT = 1_000_000


def canonical(obj):
    return encoded(obj) + b"\n"


def inputs(task, record):
    exact(task, "schema nonce source plan station audit")
    need(task["schema"] == SCHEMA and pin(task["nonce"]) and pin(task["source"])
         and task["plan"] in PLANS, "invalid shared request")
    data, files = publisher.verify(record, task["source"], quiet=True)
    profile, _, _ = publisher.validate(data)
    contract = digest(files["contract.json"])
    desired = imported.contract(files["contract.json"], contract)
    baseline, journal = imported.imported(desired, files["baseline.json"], files["journal.jsonl"])
    station, audit = task["station"], task["audit"]
    exact(station, "schema " + " ".join(SCOPE) +
          " client_id current reconnect replacement_id old_stays_offline")
    exact(audit, "schema " + " ".join(SCOPE) + " client_id history")
    need(station["schema"] == STATION and audit["schema"] == AUDIT, "unknown shared policy schema")
    for policy in (station, audit):
        need(type(policy["base"]) is int and type(policy["tip"]) is int and
             all(policy[k] == desired[k] for k in SCOPE[:-1]), "policy window differs from source")
    topic = station["topic"]
    need(type(topic) is str and topic == audit["topic"] and topic in baseline and topic in desired["required"],
         "both policies must name the same exact topic with a seeded value")
    need(type(station["current"]) is str and station["current"] == desired["required"][topic],
         "current must match a nonempty required retained value")
    writes = [value for name, value in journal if name == topic]
    need(0 < len(writes) <= 16 and all(value is not None for value in writes),
         "shared topic needs a closed window of 1..16 writes with no deletion")
    need(type(audit["history"]) is list and audit["history"] == writes,
         "independent audit sequence differs from the verified source journal")
    replaced = station["reconnect"] == "new-clean-allowed"
    new_id = station["replacement_id"]
    if replaced:
        need(station["old_stays_offline"] is True and type(new_id) is str,
             "replacement requires a separate ID and explicit old-station isolation")
    else:
        need(station["reconnect"] == "resume-required" and station["old_stays_offline"] is False
             and new_id is None, "unsupported station identity or permission")
    need(task["plan"] != REPLACEMENT or replaced, "requested new station is not authorized")
    cids = [station["client_id"], audit["client_id"]] + ([new_id] if replaced else [])
    # Capture uses 10 lowercase hex for temporary clean IDs. Reserve that
    # namespace; an observation must never reset a durable subscription.
    need(all(type(cid) is str and re.fullmatch("[A-Za-z0-9]{1,23}", cid)
             and not re.fullmatch("[0-9a-f]{10}", cid) for cid in cids),
         "use alphanumeric IDs of 1..23 characters outside the lab's 10-hex namespace")
    need(len(set(cids)) == len(cids) and profile.get("client_id") not in cids,
         "publisher, station, audit and replacement identities must be distinct")
    return SimpleNamespace(desired=desired, contract=contract, baseline=baseline, journal=journal,
                           topic=topic, replace=replaced)


def prepare(args):
    task = dict(schema=SCHEMA, nonce=secrets.token_hex(32), source=args.receipt, plan=args.plan,
                station=parse(read(args.station, 16384)), audit=parse(read(args.audit, 16384)))
    source = inputs(task, args.record)
    raw = canonical(task)
    need(not args.out.resolve().is_relative_to(args.record.resolve()), "keep trial outside source evidence")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(args.out/"request.json", raw)
    if not args.json:
        print("PREPARED ONLY | no broker started")
        print("Check the separate policies, closed journal and requested plan against your release approval:")
        print(encoded(task).decode())
        print("Source contract SHA256:", source.contract)
        print("Run SHA256:", digest(raw))
    else:
        print(json.dumps(dict(prepared=True, request=task, run=digest(raw), contract=source.contract,
                              deployment=False), sort_keys=True))
    return 0


def request(args, closed=False):
    expected = {"request.json", "result.json"} if closed else {"request.json"}
    root = args.trial
    need(root.is_dir() and not root.is_symlink() and {p.name for p in root.iterdir()} == expected,
         "missing, reused or unexpected shared trial files")
    raw = read(root/"request.json", 65536)
    need(pin(args.run) and digest(raw) == args.run, "different shared run or policies")
    task = parse(raw)
    source = inputs(task, args.record)
    need(canonical(task) == raw and (task["source"], task["plan"]) == (args.receipt, args.plan),
         "different source, requested plan or noncanonical request")
    return task, source


def fresh_station(q, client, topic):
    hello = guest.packet(0x10, guest.field(b"MQTT") + b"\4\2\0\x3c" + guest.field(client.encode()))
    name = guest.field(topic.encode())
    sub = guest.packet(0x82, b"\0\1" + name + b"\0")
    response = returning.exchange(q, hello + sub)
    expected = returning.NEW + guest.packet(0x90, b"\0\1\0")
    need(response.startswith(expected), "replacement did not start new with an exact subscription")
    payload, tail = guest.unpack(response[len(expected):], 0x31)
    need(payload.startswith(name) and len(name) < len(payload) <= len(name)+512 and not tail,
         "missing or ambiguous replacement setting")
    value = payload[len(name):].decode()
    need(value.isprintable(), "bad replacement value")
    return [value]


def observed_row(policy, audit, source, retained, settings, history, resumed, audit_resumed):
    need(settings and audit_resumed, "missing station setting or resumed audit evidence")
    errors = {}
    if retained != source.desired["required"]:
        errors["retained"] = "required retained state differs"
    if settings[0] != policy["current"]:
        errors["station"] = "wrong first setting"
    elif any(v != policy["current"] for v in settings):
        errors["station"] = "unexpected later setting"
    if history != audit["history"]:
        errors["audit"] = "incomplete or different ordered history"
    return dict(retained=retained, station=settings, audit=history, station_resumed=resumed,
                audit_resumed=audit_resumed, errors=errors)


def matrix(q, task, run, source):
    q.socket, q.target = True, source.desired["target"]
    q.setup(run)
    q.withdrawn = True
    station, audit = task["station"], task["audit"]
    topic = source.topic
    clients = [dict(client_id=p["client_id"], topic=topic, queue_at_backup="empty")
               for p in (station, audit)]
    marker = "rpctl/" + run[:12]

    def enter(label):
        need(q.command("echo SHARED=" + label) == "SHARED=" + label, "wrong plan marker")

    def restore(name, fingerprint):
        q.command("cp %s state.db && cmp %s state.db" % (name, name))
        need(q.checkpoint("state.db") == fingerprint, "wrong restored checkpoint")

    def retained():
        required = source.desired["required"]
        actual = q.observations({"witness": marker, "required": {**required, marker: run}})
        need(actual.pop(marker) == run, "replay closure missing on broker restart")
        return actual

    with q.broker(OLD):
        for k, v in source.baseline.items():
            q.put(k, v)
        for client in clients:
            returning.enroll(q, client, source.baseline)
    q.command("mv state.db v1.bak")
    backup = q.checkpoint("v1.bak")
    restore("v1.bak", backup)
    with q.broker(OLD):
        queues = [returning.probe(q, client, source.baseline, source.desired["required"])
                  for client in clients]
    q.command("mv state.db probed.db")
    need(queues == [[], []], "both backed up sessions must initially be empty")

    choices = returning.strategies(clients[0], source.journal)
    rows = {}
    for plan in PLANS[:2]:
        variants = ((plan, REPLACEMENT) if plan == "session-journal" and source.replace else (plan,))
        enter("apply-" + plan)
        restore("v1.bak", backup)
        with q.broker(OLD):
            for name, value in choices[plan]:
                q.put(name, value)
            q.put(marker, run)
        q.command("mv state.db v2.saved")
        checkpoint = q.checkpoint("v2.saved")
        for variant in variants:
            enter(variant)
            restore("v2.saved", checkpoint)
            with q.broker(OLD) as pid:
                view = retained()
                if variant == REPLACEMENT:
                    messages = fresh_station(q, station["replacement_id"], topic)
                    resumed = False
                else:
                    resumed, messages = returning.observe(q, clients[0], choices[plan])
                    need(resumed, "required original station session not witnessed")
                present, history = returning.observe(q, clients[1], choices[plan])
                row = observed_row(station, audit, source, view, messages, history, resumed, present)
                need(retained() == view, "retained state changed while observing clients")
            # Use the stopped state after all observations in this arm. Witness
            # the old subscription on a copy, never connect it in this arm itself.
            q.command("mv state.db arm.db")
            if variant == REPLACEMENT:
                stopped = q.command("$bin/verify-sha dgst -sha256 arm.db").split()
                need(stopped and pin(stopped[-1]), "missing stopped replacement checkpoint")
                restore("arm.db", stopped[-1])
                with q.broker(OLD):
                    old, pending = returning.observe(q, clients[0], choices[plan])
                    need(old, "old station session not preserved")
                q.command("mv state.db verified-old.db && cp arm.db state.db && cmp arm.db state.db")
                need(q.checkpoint("state.db") == stopped[-1], "replacement check modified preserved state")
                q.command("mv state.db preserve.db")
                row.update(old_station_pending=pending, stopped_replacement_sha256=stopped[-1])
            q.command("mv arm.db " + variant + ".db")
            need(q.checkpoint("v1.bak") == backup and q.checkpoint("v2.saved") == checkpoint,
                 "recovery changed a preserved checkpoint")
            rows[variant] = dict(**row, checkpoint_sha256=checkpoint, restarted_pid=pid)
        q.command("mv v2.saved checkpoint-" + plan + ".db")
    enter("closed-" + run)
    need(q.offset == len(q.records), "unexpected trailing QNX evidence")
    return dict(backup_sha256=backup, initial_queues=dict(station=queues[0], audit=queues[1]), observations=rows)


def report(args, task, source, facts, *, fresh_capture=False):
    rows = facts["observations"]
    qualified = [name for name in PLANS if name in rows and not rows[name]["errors"]]
    selected = task["plan"] if task["plan"] in qualified else None
    status = 0 if selected else 2
    summary = dict(status=status, requested=task["plan"], qualified=selected, qualified_alternatives=[
        name for name in qualified if name != task["plan"]], not_tested=[name for name in PLANS if name not in rows],
        source=task["source"], contract=source.contract, run=args.run, result=args.result,
        journal_sha256=source.desired["journal_sha256"], topic=source.topic,
        station=task["station"], audit=task["audit"], **facts, deployment=False)
    if args.json:
        print(json.dumps(summary, sort_keys=True))
        return status
    print("NATIVE QNX SHARED TOPIC REHEARSAL | freshly captured and replay checked" if fresh_capture else
          "RECORDED QNX SHARED TOPIC REHEARSAL | recomputed offline, no guest started")
    print("Subscriber deliveries only, not application effects.")
    print(source.topic, "| station:", task["station"]["client_id"], "| audit:", task["audit"]["client_id"])
    print("Backup SHA256:", facts["backup_sha256"])
    for name in PLANS:
        if name not in rows:
            print(" ", name, "| not tested: replacement not authorized")
            continue
        row = rows[name]
        print(" ", name, "|", "HOLD" if row["errors"] else "met both obligations",
              "| station:", json.dumps(row["station"]), "| audit:", json.dumps(row["audit"]))
        for problem in row["errors"].values():
            print("   ", problem)
        if not row["station_resumed"]:
            print("    New clean station only. The original remains offline with its queue preserved.")
    print("Result SHA256:", args.result)
    if selected:
        print("QUALIFIED IN REHEARSAL:", selected, "(exit 0)")
    else:
        print("HOLD:", task["plan"], "does not meet both obligations (exit 2)")
        if qualified:
            print("Separately qualified:", ", ".join(qualified), "| requested plan remains blocked.")
        else:
            print("None of the tested plans met both obligations.")
    print("Synthetic closed window only. This cannot approve a deployment or assure application effects.")
    return status


def verify(args, *, fresh_capture=False):
    task, source = request(args, closed=True)
    raw = read(args.trial/"result.json", RECORD_LIMIT)
    need(pin(args.result) and digest(raw) == args.result, "different shared result")
    result = parse(raw)
    exact(result, "schema run serial")
    need(result["schema"] == SCHEMA and result["run"] == args.run
         and type(result["serial"]) is list and len(result["serial"]) <= 4096
         and canonical(result) == raw, "noncanonical, missing or mixed shared result")
    facts = matrix(guest.Capture(result["serial"]), task, args.run, source)
    return report(args, task, source, facts, fresh_capture=fresh_capture)


def capture(args):
    task, source = request(args)
    profile = source.desired["target"]
    imported.check_guest(args.guest, profile)
    # Once capture starts, a failure cannot silently reuse the approval dir.
    with (args.trial/"result.json").open("xb") as sink:
        with guest.boot_guest(args.guest) as q:
            facts = matrix(q, task, args.run, source)
        imported.check_guest(args.guest, profile)
        need(request(args, closed=True)[0] == task, "source or request changed during capture")
        result = dict(schema=SCHEMA, run=args.run, serial=q.records)
        need(matrix(guest.Capture(result["serial"]), task, args.run, source) == facts,
             "native and recorded shared outcomes differ")
        raw = canonical(result)
        need(len(raw) <= RECORD_LIMIT and len(result["serial"]) <= 4096, "shared result too large")
        sink.write(raw)
        sink.flush()
        os.fsync(sink.fileno())
    args.result = digest(raw)
    return verify(args, fresh_capture=True)
