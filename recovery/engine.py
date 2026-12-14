"""Rehearse a closed, single-writer QNX fixture; recompute every decision on readback."""
import os
import secrets
import select
import subprocess
import sys
import time
from pathlib import Path

from .contract import (NEW, OLD, PLANS, choose, digest, encoded, exact, inputs, judge,
                       need, parse, pin, read, require_evidence_entries)
from .diagnostics import Interrupted, capture_interruptions
from .guest import Capture, boot_guest

FIXED = ("request.json", "writer.json", "journal.jsonl", "serial.jsonl")


def save(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def describe(request, backup):
    return digest(encoded({"request": request, "backup": backup}))


PUBLISHER_DEFAULT = 8
PUBLISHER_MAX = 30


def publisher_limit(override, default=PUBLISHER_DEFAULT):
    if override is None:
        return default
    need(type(override) is int and 1 <= override <= PUBLISHER_MAX,
         f"publisher process timeout must be a whole number from 1 to {PUBLISHER_MAX} seconds")
    return override


def publisher_message(process, size, *, stage, limit=PUBLISHER_DEFAULT):
    # The stock child pipe is unbuffered. Bound the complete line, not only
    # the first readable byte; do not read into the next handshake message.
    end = time.monotonic() + limit
    raw = bytearray()
    while len(raw) < size:
        remaining = end - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            label = {"publisher-launch": "startup", "publisher-intent": "next intent",
                     "publisher-ack": "journal acknowledgement"}[stage]
            raise Interrupted(f"fixture publisher {label} timed out after {limit} seconds; use a fresh capture",
                              "fixture-publisher", stage, "timeout", limit)
        byte = process.stdout.read(1)
        if not byte:
            raise Interrupted("fixture publisher closed its response before the required record; use a fresh capture",
                              "fixture-publisher", stage, "output-ended")
        raw.extend(byte)
        if byte == b"\n":
            return bytes(raw)
    raise Interrupted("fixture publisher response exceeded its allowed record size; use a fresh capture",
                      "fixture-publisher", stage, "output-limit")


def publisher_exit(process, limit, role):
    try:
        status = process.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        phase = "after disconnect" if role == "trusted-publisher" else "after its input closed"
        raise Interrupted(f"publisher did not exit within {limit} seconds {phase}; use a fresh capture",
                          role, "publisher-exit", "timeout", limit) from None
    if status != 0:
        raise Interrupted("publisher exited unsuccessfully; check the approved local publisher",
                          role, "publisher-exit", "nonzero-exit")


def application_writes(target, directory, w, anchor):
    """Process boundary: publisher knows its own intents and ACKs, not expected state."""
    args = [sys.executable, "-IBS", str(Path(__file__).with_name("writer.py")),
            str(directory / "writer.json"), str(directory / "journal.jsonl"), anchor]
    exchanges = []
    previous = anchor
    process = None
    if target.live:
        try:
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, env={}, bufsize=0)
        except OSError:
            raise Interrupted("could not start the fixed fixture publisher; check local Python and use a fresh capture",
                              "fixture-publisher", "publisher-launch", "could-not-start") from None
    try:
        for index, event in enumerate(w["changes"]):
            if process:
                intent = publisher_message(process, 2048, stage="publisher-intent" if index else "publisher-launch")
                need(intent == encoded(event) + b"\n", "independent publisher intent differs")
                event = parse(intent)
            packet = target.put(event["topic"], event["value"])
            exchanges.append(packet)
            if process:
                process.stdin.write(encoded(packet) + b"\n")
                process.stdin.flush()
            previous = digest(encoded({"event": event, "exchange": packet, "previous": previous}))
            if process:
                need(publisher_message(process, 80, stage="publisher-ack") == (previous + "\n").encode(),
                     "publisher did not durably record this PUBACK")
        if process:
            process.stdin.close()
            publisher_exit(process, PUBLISHER_DEFAULT, "fixture-publisher")
            need(not process.stdout.read(1), "journal not sealed")
    finally:
        if process:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            finally:
                process.stdout.close()
                process.stdin.close()
    return exchanges, previous


def journal(raw, w, exchanges, anchor, terminal):
    rows = raw.splitlines(keepends=True)
    need(len(rows) == len(exchanges) == len(w["changes"]), "incomplete acknowledgement journal")
    prior = anchor
    result = []
    for event, packet, data in zip(w["changes"], exchanges, rows):
        need(data == encoded({"event": event, "exchange": packet, "previous": prior}) + b"\n",
             "wrong, stale or out-of-order publisher acknowledgement")
        prior = digest(data[:-1])
        result.append(parse(data)["event"])
    need(prior == terminal, "journal does not match the last acknowledgement")
    return result


def ordered(items):
    return [{"topic": key, "op": "put", "value": value} for key, value in items.items()]


def workflow(q, directory, p, request, w, inventory, raw_ledger=None):
    binding = digest(encoded(request))
    q.setup(binding)
    with q.broker(OLD):
        for topic, value in w["seed"].items():
            q.put(topic, value)
    q.command("cp state.db v1.bak && cmp state.db v1.bak")
    backup = q.checkpoint("v1.bak")
    anchor = describe(request, backup)

    with q.broker(NEW):
        exchanges, last = application_writes(q, directory, w, anchor)
    # Re-read what the *source* broker persisted before any recovery attempt.
    with q.broker(NEW):
        before = q.observations(p)
    need(not judge(p, before)["errors"], "source checkpoint does not meet precommitted requirements")
    q.withdrawn = True
    q.command("mv state.db v2.saved")
    withdrawn = q.checkpoint("v2.saved")
    need(backup != withdrawn, "old and new checkpoints unexpectedly identical")
    seal = digest(encoded({"binding": binding, "chain": last, "source": withdrawn}))
    need(q.command("echo WITHDRAWN=" + seal) == "WITHDRAWN=" + seal,
         "source withdrawal did not match the publisher journal")

    # No payloads are reconstructed from a policy hash, from silence or from
    # observations of the updated broker. Replay only a complete validated log.
    ledger = read(directory / "journal.jsonl", 65536) if q.live else raw_ledger
    changes = journal(ledger, w, exchanges, anchor, last)
    recipes = {
        "backup": (True, []),
        "empty-changes": (False, changes),
        "backup-positive": (True, [e for e in changes if e["op"] == "put"]),
        "backup-journal": (True, changes),
    }
    if inventory is not None:
        recipes["inventory"] = (False, ordered(inventory))

    result = {}
    for name, (use_backup, replay) in recipes.items():
        need(name in PLANS, "unknown plan")
        need(q.command("echo REHEARSE=" + name) == "REHEARSE=" + name, "plan changed")
        if use_backup:
            q.command("cp v1.bak state.db && cmp v1.bak state.db")
            need(q.checkpoint("state.db") == backup, "wrong backup restored")
        else:
            q.command("test ! -e state.db")
        with q.broker(OLD):
            for event in replay:
                q.put(event["topic"], event["value"])
        # A successful publish, a ready port or an in-memory result is insufficient.
        saved = q.checkpoint("state.db")
        with q.broker(OLD) as pid:
            seen = q.observations(p)
        result[name] = dict(judge(p, seen), restarted_pid=pid, checkpoint=saved)
        q.command("mv state.db " + name + ".db")
    need(q.checkpoint("v1.bak") == backup and q.checkpoint("v2.saved") == withdrawn,
         "an original checkpoint changed during rehearsal")
    need(q.command("echo CLOSED=" + binding) == "CLOSED=" + binding, "unclean ending")
    need(q.offset == len(q.records), "trailing unaccounted serial data")
    return result


def files(directory, p):
    names = list(FIXED) + (["inventory.json"] if p["inventory_sha256"] else [])
    require_evidence_entries(directory, names, "Capture evidence directory")
    return {name: read(directory / name, 1000000 if name == "serial.jsonl" else 65536) for name in names}


def identity(all_files):
    return digest(encoded({name: digest(data) for name, data in all_files.items()}))


def verify(directory, p, contract_hash, expected, plan):
    raw = files(directory, p)
    need(pin(expected) and identity(raw) == expected, "receipt does not match the independently supplied pin")
    request = parse(raw["request.json"])
    exact(request, "contract nonce")
    need(request["contract"] == contract_hash and pin(request["nonce"]), "wrong release or trial binding")
    w, inv = inputs(p, raw["writer.json"], raw.get("inventory.json"))
    records = [parse(line) for line in raw["serial.jsonl"].splitlines()]
    q = Capture(records)
    results = workflow(q, directory, p, request, w, inv, raw["journal.jsonl"])
    return results, choose(results, plan)


def capture(directory, p, contract_hash, writer_raw, inventory_raw, guest, plan):
    w, inv = inputs(p, writer_raw, inventory_raw)
    need(plan != "inventory" or inv is not None, "inventory was not provided")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    request = {"contract": contract_hash, "nonce": secrets.token_hex(32)}
    save(directory / "request.json", encoded(request) + b"\n")
    save(directory / "writer.json", writer_raw)
    if inv is not None:
        save(directory / "inventory.json", inventory_raw)
    with capture_interruptions(directory, "native-guest", "fixture-rehearsal"), boot_guest(guest) as q:
        try:
            live = workflow(q, directory, p, request, w, inv)
        finally:
            save(directory / "serial.jsonl", b"".join(encoded(r) + b"\n" for r in q.records))
    receipt = identity(files(directory, p))
    checked, selected = verify(directory, p, contract_hash, receipt, plan)
    need(checked == live, "archive and live results disagree")
    return checked, selected, receipt
