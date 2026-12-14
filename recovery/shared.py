"""Compare two subscriber obligations for one retained setting in a disposable lab."""
from types import SimpleNamespace
import base64
import json
import os
import re
import secrets
import stat

from . import guest, imported, publisher, returning
from .contract import OLD, digest, encoded, exact, need, parse, pin, read
from .diagnostics import capture_interruptions
from .engine import save

SCHEMA = "qnx-shared/1"
EXTERNAL_SCHEMA = "qnx-shared/2"
BACKLOG_SCHEMA = "qnx-shared/3"
DUAL_SCHEMA = "qnx-shared/4"
OWNED_SCHEMAS = (EXTERNAL_SCHEMA, BACKLOG_SCHEMA, DUAL_SCHEMA)
REPLACEMENT_APPROVAL_SCHEMA = "qnx-shared-owned-replacement/1"
PREFIX_SCHEMA = "qnx-shared-audit-prefix/1"
FACTS_SCHEMA = "qnx-shared-checkpoint/1"
CHECKPOINT_LIMIT = 16 * 1024
STATION = "qnx-shared-station/1"
AUDIT = "qnx-shared-audit/1"
PLANS = ("session-journal", "session-latest", "journal-new-station")
REPLACEMENT = PLANS[-1]
SCOPE = ("gateway", "release", "base", "tip", "topic")
RECORD_LIMIT = 1_000_000


def canonical(obj):
    return encoded(obj) + b"\n"


def read_checkpoint(path, expected):
    need(path is not None and pin(expected), "supply a regular checkpoint and its separately approved SHA256")
    # Do not follow a final symlink or block on a named pipe. Never open for write.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        need(stat.S_ISREG(os.fstat(f.fileno()).st_mode), "checkpoint must be a regular file")
        raw = f.read(CHECKPOINT_LIMIT + 1)
    need(0 < len(raw) <= CHECKPOINT_LIMIT, "checkpoint must be 1..16384 bytes in this lab mode")
    need(digest(raw) == expected, "checkpoint does not match the separately approved SHA256")
    return raw


def audit_backlog(approved, backup, station, audit, writes):
    exact(approved, "sha256 record")
    raw, record = approved["sha256"], approved["record"]
    need(pin(raw) and digest(canonical(record)) == raw, "wrong independently approved audit prefix SHA256")
    exact(record, "schema " + " ".join(SCOPE) + " checkpoint_sha256 station_id audit_id history")
    need(record["schema"] == PREFIX_SCHEMA and record["checkpoint_sha256"] == backup
         and type(record["base"]) is int and type(record["tip"]) is int
         and all(record[k] == station[k] for k in SCOPE)
         and record["station_id"] == station["client_id"] and record["audit_id"] == audit["client_id"],
         "audit prefix must bind the exact backup, scope and both original client identities")
    history = record["history"]
    need(type(history) is list and 1 <= len(history) and len(history) + len(writes) <= 16
         and all(type(v) is str and v.isprintable() and 0 < len(v.encode("utf-8")) <= 512 for v in history),
         "audit prefix must be a known nonempty ordered list with at most 16 deliveries including the journal")
    return history


def separately_approved_replacement(approved, task, station, audit):
    exact(approved, "sha256 record")
    raw, record = approved["sha256"], approved["record"]
    need(pin(raw) and digest(canonical(record)) == raw,
         "wrong separately approved replacement permission SHA256")
    exact(record, "schema source_sha256 checkpoint_sha256 facts_sha256 audit_prefix_sha256 "
          "station_id audit_id replacement_id old_stays_offline " + " ".join(SCOPE))
    need(record["schema"] == REPLACEMENT_APPROVAL_SCHEMA and record["old_stays_offline"] is True
         and (record["source_sha256"], record["checkpoint_sha256"], record["facts_sha256"],
              record["audit_prefix_sha256"]) == (
                task["source"], task["checkpoint"]["sha256"], digest(canonical(task["checkpoint"]["facts"])),
                task["audit_prefix"]["sha256"])
         and type(record["base"]) is int and type(record["tip"]) is int
         and all(record[k] == station[k] for k in SCOPE)
         and (record["station_id"], record["audit_id"], record["replacement_id"]) ==
             (station["client_id"], audit["client_id"], station["replacement_id"]),
         "replacement permission must bind this source, checkpoint, approved queues and exact identities")


def approved_checkpoint(checkpoint, station, audit, desired, writes, *, prefix=None, dual_pending=False):
    exact(checkpoint, "sha256 facts")
    need(pin(checkpoint["sha256"]), "missing approved checkpoint SHA256")
    facts = checkpoint["facts"]
    exact(facts, "schema origin gateway release base tip topic broker_version broker_sha256 station_id audit_id station_pending audit_pending")
    need(facts["schema"] == FACTS_SCHEMA and facts["origin"] == "operator-owned-stopped-qnx-lab",
         "only an operator-owned, stopped QNX lab checkpoint is supported")
    need(type(facts["base"]) is int and type(facts["tip"]) is int
         and all(facts[k] == station[k] for k in SCOPE)
         and facts["station_id"] == station["client_id"] and facts["audit_id"] == audit["client_id"],
         "checkpoint facts must match the approved topic, revision window and both client IDs")
    need(facts["broker_version"] == desired["destination"] == "2.0.23"
         and facts["broker_sha256"] == desired["target"]["broker_sha256"],
         "checkpoint must come from the exact approved Mosquitto 2.0.23 QNX lab build")
    if not dual_pending:
        need(station["reconnect"] == "resume-required",
             "external checkpoint requires both original identities; replacement is unsupported")
    queued = facts["station_pending"]
    need(type(queued) is list and len(queued) + len(writes) <= 16
         and all(type(v) is str and v.isprintable() and 0 < len(v.encode("utf-8")) <= 512 for v in queued),
         "declare the exact station queue, with at most 16 deliveries including the journal")
    if prefix is None:
        need(facts["audit_pending"] == [], "pre-window auditor messages are unsupported; declare an empty audit queue")
        return [queued, []]
    if dual_pending:
        need(queued, "dual pending mode needs a separately declared nonempty station queue")
    else:
        need(queued == [], "known audit backlog mode requires an empty starting station queue")
    planned = audit_backlog(prefix, checkpoint["sha256"], station, audit, writes)
    need(facts["audit_pending"] == planned, "checkpoint facts differ from the independently approved audit prefix")
    return [queued, planned]


def inputs(task, record):
    schema = task.get("schema") if type(task) is dict else None
    external = schema in OWNED_SCHEMAS
    dual_pending = schema == DUAL_SCHEMA
    backlog = schema in (BACKLOG_SCHEMA, DUAL_SCHEMA)
    exact(task, "schema nonce source plan station audit" + (" checkpoint" if external else "")
          + (" audit_prefix" if backlog else "") + (" replacement_approval" if dual_pending else ""))
    need(schema in (SCHEMA, *OWNED_SCHEMAS) and pin(task["nonce"]) and pin(task["source"])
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
    checkpoint = task.get("checkpoint")
    prefix = task.get("audit_prefix")
    need(not backlog or type(prefix) is dict, "known audit backlog needs independently approved prefix evidence")
    initial = approved_checkpoint(checkpoint, station, audit, desired, writes,
                                  prefix=prefix, dual_pending=dual_pending) if external else None
    if dual_pending:
        permission = task["replacement_approval"]
        if replaced:
            need(type(permission) is dict, "an owned checkpoint replacement needs separate pinned permission")
            separately_approved_replacement(permission, task, station, audit)
        else:
            need(permission is None, "the current policy requires the original station; replacement is not permitted")
    expected_audit = initial[1] + writes if backlog else audit["history"]
    return SimpleNamespace(desired=desired, contract=contract, baseline=baseline, journal=journal,
                           topic=topic, replace=replaced, checkpoint=checkpoint, initial=initial,
                           backlog=backlog, dual_pending=dual_pending, expected_audit=expected_audit)


def prepare(args):
    task = dict(schema=SCHEMA, nonce=secrets.token_hex(32), source=args.receipt, plan=args.plan,
                station=parse(read(args.station, 16384)), audit=parse(read(args.audit, 16384)))
    chosen = (args.checkpoint, args.checkpoint_pin, args.checkpoint_facts)
    if any(x is not None for x in chosen):
        need(all(x is not None for x in chosen), "supply all three checkpoint approval arguments or none")
        task.update(schema=EXTERNAL_SCHEMA, checkpoint={
            "sha256": args.checkpoint_pin, "facts": parse(read(args.checkpoint_facts, 16384))})
    prefix_path = getattr(args, "audit_prefix", None)
    prefix_pin = getattr(args, "audit_prefix_pin", None)
    if prefix_path is not None or prefix_pin is not None:
        need(all(x is not None for x in chosen) and prefix_path is not None and pin(prefix_pin),
             "known audit backlog needs a stopped checkpoint plus a separately approved prefix and SHA256")
        raw = read(prefix_path, 16384)
        need(digest(raw) == prefix_pin, "wrong independently approved audit prefix SHA256")
        prefix = parse(raw)
        need(canonical(prefix) == raw, "require canonical independently approved audit prefix")
        task.update(schema=BACKLOG_SCHEMA, audit_prefix=dict(sha256=prefix_pin, record=prefix))
    dual_pending = getattr(args, "dual_pending", False)
    approval_path = getattr(args, "replacement_approval", None)
    approval_pin = getattr(args, "replacement_approval_pin", None)
    if dual_pending:
        need(task["schema"] == BACKLOG_SCHEMA,
             "dual pending mode needs stopped checkpoint facts and an independently pinned audit prefix")
        task.update(schema=DUAL_SCHEMA, replacement_approval=None)
        if approval_path is not None or approval_pin is not None:
            need(approval_path is not None and pin(approval_pin), "supply both replacement approval file and saved SHA256")
            raw = read(approval_path, 16384)
            need(digest(raw) == approval_pin, "wrong separately approved replacement permission SHA256")
            approval = parse(raw)
            need(canonical(approval) == raw, "require canonical replacement approval bytes")
            task["replacement_approval"] = dict(sha256=approval_pin, record=approval)
    else:
        need(approval_path is None and approval_pin is None, "replacement approval applies only with --dual-pending")
    source = inputs(task, args.record)
    if source.checkpoint is not None:
        read_checkpoint(args.checkpoint, source.checkpoint["sha256"])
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


def prove_unused_replacement(q, client):
    # This non-clean CONNECT avoids clearing a dormant durable session. The
    # probe can create a session on its *sacrificial* branch; never use that DB
    # for the measured replacement. A clean CONNACK alone proves no absence.
    hello = returning.connect({"client_id": client})
    need(returning.exchange(q, hello) == returning.NEW,
         "replacement identity is already enrolled or absence is unproven on the sacrificial replay checkpoint")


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
    if history != (source.expected_audit if source.backlog else audit["history"]):
        errors["audit"] = "incomplete or different ordered history"
    return dict(retained=retained, station=settings, audit=history, station_resumed=resumed,
                audit_resumed=audit_resumed, errors=errors)


def stage_checkpoint(q, raw, expected):
    if q.live:
        need(raw is not None and digest(raw) == expected, "changed checkpoint before guest transfer")
        # This is a data transfer, not a guest observation. Omit its echo bytes
        # from the receipt so the stopped database is never distributed in a
        # recording. The next ordinary command checks the native file's digest.
        start = q.offset
        try:
            transport = base64.b64encode(raw).decode("ascii")
            for i in range(0, len(transport), 192):
                q.command("printf '%s' '" + transport[i:i + 192] + "' | base64 -d "
                          + (">" if i == 0 else ">>") + "v1.bak")
        finally:
            del q.records[start:]
            q.offset = start
    need(q.checkpoint("v1.bak") == expected, "staged native checkpoint does not match its approved SHA256")
    return expected


def probe_checkpoint(q, source, clients):
    expected = {topic: source.baseline.get(topic) for topic in source.desired["required"]}
    need(q.observations({"witness": source.topic, "required": expected}) == expected,
         "checkpoint retained baseline differs from the verified source")
    observed = []
    for client, declared in zip(clients, source.initial):
        hello = returning.connect(client)
        reply = returning.exchange(q, hello)
        need(reply.startswith(returning.RESUMED), "required durable client is absent on the imported checkpoint")
        frames = returning.decode(reply[4:], source.topic, 0x32)
        values = returning.values(source.topic, frames)
        need(values == declared, "checkpoint queue differs from the independently declared starting queue")
        returning.settle(q, hello, frames, 0x32)
        observed.append(values)
    return observed


def observe_backlogged_audit(q, client):
    # The separately acknowledged original deliveries, not protocol retries, are
    # the observation. A complete but different stream can HOLD; absent or
    # inconsistent capture is not enough evidence to classify a plan.
    hello = returning.connect(client)
    reply = returning.exchange(q, hello)
    need(reply.startswith(returning.RESUMED), "required original audit session not witnessed")
    frames = returning.decode(reply[4:], client["topic"], 0x32)
    need(frames, "no witnessed audit deliveries after restoring the plan")
    delivered = returning.values(client["topic"], frames)
    returning.settle(q, hello, frames, 0x32)
    return True, delivered


def confirm_drained(q, clients):
    for client in clients:
        need(returning.exchange(q, returning.connect(client)) == returning.RESUMED,
             "original session missing or queue not empty after acknowledging deliveries and restarting")


def matrix(q, task, run, source, raw_checkpoint=None):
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

    if source.checkpoint is None:
        with q.broker(OLD):
            for k, v in source.baseline.items():
                q.put(k, v)
            for client in clients:
                returning.enroll(q, client, source.baseline)
        q.command("mv state.db v1.bak")
        backup = q.checkpoint("v1.bak")
    else:
        backup = stage_checkpoint(q, raw_checkpoint, source.checkpoint["sha256"])
    restore("v1.bak", backup)
    with q.broker(OLD):
        if source.checkpoint is None:
            queues = [returning.probe(q, client, source.baseline, source.desired["required"])
                      for client in clients]
        else:
            queues = probe_checkpoint(q, source, clients)
    q.command("mv state.db probed.db")
    if source.checkpoint is None:
        need(queues == [[], []], "both backed up sessions must initially be empty")
    else:
        need(q.checkpoint("v1.bak") == backup, "initial queue probe changed the supplied checkpoint")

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
            owned_replacement = source.dual_pending and variant == REPLACEMENT
            if owned_replacement:
                enter("replacement-identity-probe")
                restore("v2.saved", checkpoint)
                with q.broker(OLD):
                    prove_unused_replacement(q, station["replacement_id"])
                q.command("mv state.db replacement-id-probe.db")
                need(q.checkpoint("v2.saved") == checkpoint, "identity probe changed the preserved replay checkpoint")
            enter(variant)
            restore("v2.saved", checkpoint)
            with q.broker(OLD) as pid:
                view = retained()
                if variant == REPLACEMENT:
                    messages = fresh_station(q, station["replacement_id"], topic)
                    resumed = False
                else:
                    resumed, messages = returning.observe(q, clients[0], choices[plan], queues[0])
                    need(resumed, "required original station session not witnessed")
                if source.backlog:
                    present, history = observe_backlogged_audit(q, clients[1])
                else:
                    present, history = returning.observe(q, clients[1], choices[plan], queues[1])
                row = observed_row(station, audit, source, view, messages, history, resumed, present)
                need(retained() == view, "retained state changed while observing clients")
            # Use the stopped state after all observations in this arm. Witness
            # the old subscription on a copy, never connect it in this arm itself.
            q.command("mv state.db arm.db")
            if source.backlog:
                stopped = q.checkpoint("arm.db")
                restore("arm.db", stopped)
                with q.broker(OLD):
                    # Never observe the parked old station on the measured
                    # replacement branch, and do not require its queue to drain.
                    confirm_drained(q, clients[1:] if owned_replacement else clients)
                q.command("mv state.db drained.db")
                need(q.checkpoint("arm.db") == stopped, "queue confirmation changed the preserved observation")
            if variant == REPLACEMENT:
                stopped = q.command("$bin/verify-sha dgst -sha256 arm.db").split()
                need(stopped and pin(stopped[-1]), "missing stopped replacement checkpoint")
                restore("arm.db", stopped[-1])
                with q.broker(OLD):
                    if owned_replacement:
                        old, pending = returning.observe(q, clients[0], choices[plan], queues[0])
                    else:
                        old, pending = returning.observe(q, clients[0], choices[plan])
                    need(old, "old station session not preserved")
                q.command("mv state.db verified-old.db && cp arm.db state.db && cmp arm.db state.db")
                need(q.checkpoint("state.db") == stopped[-1], "replacement check modified preserved state")
                q.command("mv state.db preserve.db")
                row.update(old_station_pending=pending, stopped_replacement_sha256=stopped[-1])
                if owned_replacement:
                    row.update(replacement_id_unused=True, replacement_probe_checkpoint_sha256=checkpoint)
            q.command("mv arm.db " + variant + ".db")
            need(q.checkpoint("v1.bak") == backup and q.checkpoint("v2.saved") == checkpoint,
                 "recovery changed a preserved checkpoint")
            rows[variant] = dict(**row, checkpoint_sha256=checkpoint, restarted_pid=pid)
        q.command("mv v2.saved checkpoint-" + plan + ".db")
    enter("closed-" + run)
    need(q.offset == len(q.records), "unexpected trailing QNX evidence")
    return dict(backup_sha256=backup, initial_queues=dict(station=queues[0], audit=queues[1]), observations=rows)


def audit_difference(expected, observed):
    """Compare observed positions, not identities of individual publishes."""
    for index, (wanted, actual) in enumerate(zip(expected, observed), 1):
        if wanted != actual:
            return f"entry #{index}: expected {json.dumps(wanted)}, observed {json.dumps(actual)}"
    if len(observed) < len(expected):
        index = len(observed)
        return f"entry #{index + 1}: missing expected {json.dumps(expected[index])}"
    if len(observed) > len(expected):
        index = len(expected)
        return f"entry #{index + 1}: unexpected extra {json.dumps(observed[index])}"
    return None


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
    if source.checkpoint is not None:
        summary["checkpoint"] = source.checkpoint
    if source.backlog:
        summary.update(audit_prefix=task["audit_prefix"], expected_audit_history=source.expected_audit,
                       app_readback_required=True)
    dual_pending = getattr(source, "dual_pending", False)
    if dual_pending:
        approved = task["replacement_approval"]
        summary.update(dual_pending=True, replacement_approval_sha256=approved["sha256"] if approved else None)
    if args.json:
        print(json.dumps(summary, sort_keys=True))
        return status
    print("NATIVE QNX SHARED TOPIC REHEARSAL | freshly captured and replay checked" if fresh_capture else
          "RECORDED QNX SHARED TOPIC REHEARSAL | recomputed offline, no guest started")
    print("Subscriber deliveries only, not application effects.")
    print(source.topic, "| station:", task["station"]["client_id"], "| audit:", task["audit"]["client_id"])
    print("Backup SHA256:", facts["backup_sha256"])
    if source.checkpoint is not None:
        if dual_pending:
            print("Operator-owned stopped QNX lab backup with two declared nonempty queues.")
            if approved:
                print("Separately approved replacement SHA256:", approved["sha256"])
                print("Isolation of the original is an operator prerequisite, not enforced on live devices.")
            else:
                print("Original identities required by policy; replacement not authorized or tested.")
        else:
            print("Operator-owned stopped QNX lab backup. Original sessions required; replacement not tested.")
        print("Pre-window station queue:", json.dumps(facts["initial_queues"]["station"]))
    if source.backlog:
        print("Approved audit prefix SHA256:", task["audit_prefix"]["sha256"])
        print("Pre-window audit queue:", json.dumps(facts["initial_queues"]["audit"]))
        print("Both saved app outcomes must also be verified; this is only the delivery decision.")
    for name in PLANS:
        if name not in rows:
            reason = "original identities required for an imported checkpoint" if source.checkpoint is not None and not dual_pending else "replacement not authorized"
            print(" ", name, "| not tested:", reason)
            continue
        row = rows[name]
        print(" ", name, "|", "HOLD" if row["errors"] else "met both obligations",
              "| station:", json.dumps(row["station"]), "| audit:", json.dumps(row["audit"]))
        if name == task["plan"]:
            required = source.desired["required"]
            retained = row["retained"]
            count = sum(topic in retained and retained[topic] == wanted for topic, wanted in required.items())
            print(f"    Retained requirements met: {count}/{len(required)}")
            expected = source.expected_audit if source.backlog else task["audit"]["history"]
            delivered = row["audit"]
            print(f"    Audit deliveries observed: {len(delivered)}/{len(expected)} expected "
                  "(application saves not checked)")
            difference = audit_difference(expected, delivered)
            if difference:
                print("    First audit difference at " + difference)
            else:
                print("    Audit history matches the expected order.")
        for problem in row["errors"].values():
            print("   ", problem)
        if not row["station_resumed"]:
            print("    New clean station only. The original remains offline with its queue preserved.")
            if dual_pending:
                print("    Replacement ID unused on the preserved replay checkpoint; old queue witnessed on a separate copy:",
                      json.dumps(row["old_station_pending"]))
    print("Result SHA256:", args.result)
    if selected:
        print("DELIVERIES QUALIFIED, APP CHECK REQUIRED:" if source.backlog else "QUALIFIED IN REHEARSAL:",
              selected, "(exit 0)")
    else:
        print("HOLD:", task["plan"], "does not meet both obligations (exit 2)")
        if qualified:
            print("Separately qualified:", ", ".join(qualified), "| requested plan remains blocked.")
        else:
            print("None of the tested plans met both obligations.")
    print("Synthetic closed window only. This cannot approve a deployment or assure application effects.")
    return status


def evidence(args):
    task, source = request(args, closed=True)
    raw = read(args.trial/"result.json", RECORD_LIMIT)
    need(pin(args.result) and digest(raw) == args.result, "different shared result")
    result = parse(raw)
    exact(result, "schema run serial")
    need(result["schema"] == task["schema"] and result["run"] == args.run
         and type(result["serial"]) is list and len(result["serial"]) <= 4096
         and canonical(result) == raw, "noncanonical, missing or mixed shared result")
    facts = matrix(guest.Capture(result["serial"]), task, args.run, source)
    return task, source, facts


def verify(args, *, fresh_capture=False):
    return report(args, *evidence(args), fresh_capture=fresh_capture)


def capture(args):
    task, source = request(args)
    profile = source.desired["target"]
    if source.checkpoint is None:
        need(args.checkpoint is None, "a synthetic approval cannot use an external checkpoint")
        checkpoint = None
    else:
        checkpoint = read_checkpoint(args.checkpoint, source.checkpoint["sha256"])
    imported.check_guest(args.guest, profile)
    # Once capture starts, a failure cannot silently reuse the approval dir.
    with (args.trial/"result.json").open("xb") as sink, \
            capture_interruptions(args.trial, "native-guest", "shared-rehearsal"):
        with guest.boot_guest(args.guest) as q:
            facts = matrix(q, task, args.run, source, checkpoint)
        if checkpoint is not None:
            need(read_checkpoint(args.checkpoint, source.checkpoint["sha256"]) == checkpoint,
                 "operator checkpoint changed during capture")
        imported.check_guest(args.guest, profile)
        need(request(args, closed=True)[0] == task, "source or request changed during capture")
        result = dict(schema=task["schema"], run=args.run, serial=q.records)
        need(matrix(guest.Capture(result["serial"]), task, args.run, source) == facts,
             "native and recorded shared outcomes differ")
        raw = canonical(result)
        need(len(raw) <= RECORD_LIMIT and len(result["serial"]) <= 4096, "shared result too large")
        sink.write(raw)
        sink.flush()
        os.fsync(sink.fileno())
    args.result = digest(raw)
    return verify(args, fresh_capture=True)
