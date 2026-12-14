"""Replay a closed external stream, not a desired-state generator.

The operator pins source exports, independent requirements and a trusted,
dedicated QNX target. Only the destination slot runs inside the new trial.
"""
import hashlib
import json
import re
import secrets

from . import returning
from .contract import OLD, choose, digest, encoded, exact, judge, need, parse, pin, read, require_evidence_entries
from .diagnostics import capture_interruptions
from .engine import identity, save
from .guest import CHANNEL, Capture, boot_guest, unpack

SCHEMA = "qnx-import/1"
FILES = ("request.json", "baseline.json", "journal.jsonl", "serial.jsonl")
REQUIREMENTS = "schema gateway release destination base tip required"


def valid_values(values):
    need(type(values) is dict and 1 <= len(values) <= 8, "need one to eight listed topics")
    for name, val in values.items():
        need(re.fullmatch(r"[a-zA-Z0-9_./-]{1,96}", name) and not name.startswith("rpctl/"),
             "topic must be 1..96 letters, digits or _./- and outside rpctl/: " + name[:36])
        if val is not None:
            need(type(val) is str and val.isprintable() and 1 <= len(val.encode("utf-8")) <= 512,
                 name + ": use 1..512 printable UTF-8 bytes, or an explicit delete")


def contract(raw, expected):
    need(pin(expected) and digest(raw) == expected, "wrong approved contract digest")
    p = parse(raw)
    exact(p, REQUIREMENTS + " baseline_sha256 journal_sha256 target")
    need(p["schema"] == SCHEMA and pin(p["baseline_sha256"]) and pin(p["journal_sha256"]),
         "incomplete import bindings")
    for name in ("gateway", "release"):
        need(type(p[name]) is str and re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", p[name]),
             "invalid gateway or release")
    need(type(p["base"]) is int and type(p["tip"]) is int and 0 <= p["base"] < p["tip"] < 2**53
         and p["tip"] - p["base"] <= 16, "bad closed revision range")
    target = p["target"]
    exact(target, "version ready broker_sha256 ifs_sha256 disk_sha256")
    need(target["version"] == p["destination"] and type(p["destination"]) is str
         and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", p["destination"]), "wrong destination version")
    need(type(target["ready"]) is str and re.fullmatch(r"[A-Za-z0-9 _:=.-]{5,80}", target["ready"]),
         "bad guest readiness line")
    need(all(pin(target[name]) for name in ("broker_sha256", "ifs_sha256", "disk_sha256")),
         "need pinned guest, disk and destination binary")
    valid_values(p["required"])
    return p


def decode(row):
    """One export row contains exactly one retained wire PUBLISH and its PUBACK."""
    for k, limit in (("publish_hex", 1230), ("puback_hex", 8)):
        need(type(row[k]) is str and 8 <= len(row[k]) <= limit and re.fullmatch(r"[a-fA-F0-9]+", row[k]),
             "missing or malformed MQTT exchange")
    raw = bytes.fromhex(row["publish_hex"])
    ack = bytes.fromhex(row["puback_hex"])
    mid, (topic, value) = outgoing(raw)
    need(ack == b"\x40\x02"+mid, "PUBACK does not match publish identifier")
    need(row["op"] == ("put" if value is not None else "delete"),
         "explicit deletion or payload does not match the wire")
    return mid, (topic, value)


def outgoing(raw):
    """Validate a retained request before transport, without ever manufacturing an ACK."""
    body, trailer = unpack(raw, 0x33)
    need(not trailer, "not a unique retained QoS 1 PUBLISH")
    n = int.from_bytes(body[:2], "big")
    need(0 < n <= 96 and n+4 <= len(body), "short MQTT topic or identifier")
    topic = body[2:n+2].decode("ascii")
    mid = body[n+2:n+4]
    need(mid != b"\0\0", "invalid MQTT packet identifier")
    value = body[n+4:].decode("utf-8") if len(body) > n+4 else None
    valid_values({topic: value})
    return mid, (topic, value)


def imported(p, before, journal):
    need(digest(before) == p["baseline_sha256"], "wrong baseline export")
    need(digest(journal) == p["journal_sha256"], "acknowledged journal differs from pinned input")
    b = parse(before)
    exact(b, "gateway release base values")
    need(type(b["base"]) is int and all(b[k] == p[k] for k in ("gateway", "release", "base")),
         "baseline belongs to another gateway, release or revision")
    values = b["values"]
    valid_values(values)
    need(all(v is not None for v in values.values()), "baseline holds only present values")
    rows = journal.splitlines()
    need(len(rows) == p["tip"] - p["base"], "missing or extra acknowledgement")
    ids, updates, latest = set(), [], {}
    for seq, raw in enumerate(rows, p["base"]+1):
        row = parse(raw)
        exact(row, "gateway release seq op publish_hex puback_hex")
        need(row["gateway"] == p["gateway"] and row["release"] == p["release"],
             "wrong publisher export scope")
        need(type(row["seq"]) is int and row["seq"] == seq, "stale or out-of-order acknowledgement")
        mid, event = decode(row)
        need(mid not in ids, "ambiguous duplicate packet identifier in this short export")
        ids.add(mid)
        latest[event[0]] = event[1]
        updates.append(event)
    need((set(values) | set(latest)) == set(p["required"]), "topic coverage differs from contract")
    for name, wanted in p["required"].items():
        if wanted is None:
            need(name in latest and latest[name] is None, "no explicit final deletion for " + name)
    return values, updates


def frozen(requirements, target, before, journal):
    request = parse(requirements)
    exact(request, REQUIREMENTS)
    request.update(target=parse(target), baseline_sha256=digest(before), journal_sha256=digest(journal))
    raw = json.dumps(request, indent=2, sort_keys=True).encode() + b"\n"
    imported(contract(raw, digest(raw)), before, journal)
    return raw


def prepare(requirements, target, before, journal, out):
    raw = frozen(read(requirements, 65536), read(target), read(before, 65536), read(journal, 65536))
    expected = digest(raw)
    save(out, raw)
    print("PREPARED INPUTS ONLY | review requirements and save this pin separately")
    print("Contract SHA256:", expected)


def check_guest(guest, profile):
    for filename, key in (("ifs.bin", "ifs_sha256"), ("disk-qemu", "disk_sha256")):
        path = guest / filename
        need(path.is_file() and not path.is_symlink(), "missing dedicated QNX image")
        h = hashlib.sha256()
        with path.open("rb") as f:
            for data in iter(lambda: f.read(1024 * 1024), b""):
                h.update(data)
        need(h.hexdigest() == profile[key], "wrong approved guest: " + filename)


def replay(q, p, request, baseline, events, client=None, plan=None):
    if client is None:
        q.channel(request, "contract nonce")
    else:
        q.channel(request, "contract nonce returning plan")
        need(request["channel"] == CHANNEL and request["returning"] == digest(encoded(client))
             and request["plan"] == plan and plan in returning.PLANS, "wrong returning policy or plan in trial")
    q.target = p["target"]
    binding = digest(encoded(request))
    q.setup(binding)
    q.withdrawn = True
    condition = client.get("queue_at_backup") if client is not None else None
    # Reconstruct a logical snapshot through MQTT. This is not a raw database restore.
    with q.broker(OLD):
        for topic, value in baseline.items():
            q.put(topic, value)
        if client is not None:
            returning.enroll(q, client, baseline)
            if condition == "pending-seed":
                # Re-announce exactly the prior value while the subscriber is offline.
                # The retained state is unchanged; this is not part of the later journal.
                q.put(client["topic"], baseline[client["topic"]])
    q.command("cp state.db v1.bak && cmp state.db v1.bak")
    backup = q.checkpoint("v1.bak")
    witness = "rpctl/" + binding[:12]
    checks = dict(p["required"])
    queued = []
    if condition is not None:
        # Never consume a candidate's queue while inspecting its starting condition.
        q.command("cp v1.bak state.db && cmp v1.bak state.db")
        need(q.checkpoint("state.db") == backup, "wrong initial queue probe backup")
        with q.broker(OLD) as probe_pid:
            queued = returning.probe(q, client, baseline, checks)
        q.command("mv state.db probed.db")
        need(q.checkpoint("v1.bak") == backup, "initial queue probe changed the backup")
    desired = {"required": {name: digest(v.encode()) if v is not None else None
                            for name, v in checks.items()}}
    plans = {
        "backup": (True, []),
        "empty-changes": (False, events),
        "backup-positive": (True, [(t, v) for t, v in events if v is not None]),
        "backup-journal": (True, events),
    }
    if client is not None:
        plans = {name: (name != "logical-latest", writes)
                 for name, writes in returning.strategies(client, events).items()}
    rows = {}
    for i, (name, (restore, replayed)) in enumerate(plans.items(), 1):
        need(q.command("echo REHEARSE=" + name) == "REHEARSE=" + name, "plan mismatch")
        if restore:
            q.command("cp v1.bak state.db && cmp v1.bak state.db")
            need(q.checkpoint("state.db") == backup, "wrong restored baseline")
        else:
            q.command("test ! -e state.db")
        # The liveness check belongs to the isolated test, never to the user's data.
        # It must itself survive persistence; it is not counted in the score.
        control = "check" + str(i) + binding[-6:]
        with q.broker(OLD):
            if client is not None and not restore:
                # Same logical baseline, no subscription: negative control.
                for topic, value in baseline.items():
                    q.put(topic, value)
            for topic, value in replayed:
                q.put(topic, value)
            q.put(witness, control)
        checkpoint = q.checkpoint("state.db")
        with q.broker(OLD) as pid:
            observed = q.observations({"witness": witness, "required": {**checks, witness: control}})
            need(observed.pop(witness) == control, "restart control is missing or stale")
            row = dict(judge(desired, observed), restarted_pid=pid, checkpoint=checkpoint)
            if client is not None:
                resumed, delivered = returning.observe(q, client, replayed, queued if restore else ())
                if condition is not None:
                    row["backup_probe"] = dict(condition=condition, queued=queued, pid=probe_pid,
                                               backup_sha256=backup, retained_verified=True)
                need(restore or not resumed, "unexpected retained session in logical-only control")
                row["baseline_sha256"] = backup if restore else None
                row["returning"] = dict(client_id=client["client_id"], topic=client["topic"],
                                        expected_first=client["first"], session_present=resumed,
                                        delivered=delivered)
                issue = returning.assess(client, resumed, delivered)
                if issue:
                    row["errors"]["@returning"] = issue
            rows[name] = row
        q.command("mv state.db " + name + ".db")
    need(q.checkpoint("v1.bak") == backup, "baseline changed")
    need(q.command("echo CLOSED=" + binding) == "CLOSED=" + binding, "missing end of trial")
    need(q.offset == len(q.records), "unexpected trailing observations")
    return rows


def verify(directory, p, contract_hash, expected, plan, client=None):
    require_evidence_entries(directory, FILES, "Imported evidence receipt")
    files = {n: read(directory/n, 1000000 if n == "serial.jsonl" else 65536) for n in FILES}
    need(pin(expected) and identity(files) == expected, "wrong external receipt pin")
    request = parse(files["request.json"])
    need(request["contract"] == contract_hash and pin(request["nonce"]), "wrong contract or session")
    baseline, events = imported(p, files["baseline.json"], files["journal.jsonl"])
    q = Capture([parse(line) for line in files["serial.jsonl"].splitlines()])
    rows = replay(q, p, request, baseline, events, client, plan)
    return rows, choose(rows, plan)


def capture(directory, p, contract_hash, before, journal, guest, plan, client=None):
    need(plan != "inventory", "inventory is not a plan for an imported stream")
    baseline, events = imported(p, before, journal)
    check_guest(guest, p["target"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    request = {"channel": CHANNEL, "contract": contract_hash, "nonce": secrets.token_hex(32)}
    if client is not None:
        request.update(plan=plan, returning=digest(encoded(client)))
    save(directory / "request.json", encoded(request) + b"\n")
    save(directory / "baseline.json", before)
    save(directory / "journal.jsonl", journal)
    with capture_interruptions(directory, "native-guest", "imported-rehearsal"), boot_guest(guest) as q:
        try:
            rows = replay(q, p, request, baseline, events, client, plan)
        finally:
            save(directory / "serial.jsonl", b"".join(encoded(r) + b"\n" for r in q.records))
    check_guest(guest, p["target"])
    receipt = identity({n: read(directory/n, 1000000) for n in FILES})
    checked, selected = verify(directory, p, contract_hash, receipt, plan, client)
    need(rows == checked, "QNX observations and archived input disagree")
    return checked, selected, receipt
