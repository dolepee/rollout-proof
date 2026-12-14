"""Capture the *observed* baseline and MQTT exchanges on a dedicated QNX lab guest."""
import base64
import re
import secrets

from . import client, imported
from .contract import NEW, OLD, digest, encoded, exact, need, parse, pin, read, require_evidence_entries
from .diagnostics import capture_interruptions
from .engine import application_writes, describe, identity, journal, publisher_limit, save
from .guest import CHANNEL, Capture, boot_guest, check_host

INPUTS = ("writer.json", "requirements.json", "target.json")
SOURCE = INPUTS + ("request.json", "journal.jsonl", "serial.jsonl")
EXPORTS = ("baseline.json", "journal.jsonl", "contract.json")
LIMITS = ("1..8 exact topics (1..96 letters, digits or _./-); no rpctl/ prefix; "
          "1..16 consecutive retained changes; 1..512 printable UTF-8 bytes per value.")


def validate(data):
    """Never use a publisher value to fill a requirement or a missing acknowledgement."""
    app = parse(data["writer.json"])
    external = type(app) is dict and "client_id" in app
    exact(app, "gateway release base source seed " + ("client_id" if external else "changes"))
    source = app["source"]
    exact(source, "version broker_sha256")
    need(type(source["version"]) is str and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", source["version"])
         and pin(source["broker_sha256"]), "supply the approved version and SHA256 of the source broker")
    desired = parse(data["requirements.json"])
    exact(desired, imported.REQUIREMENTS)
    # Validate the operator fields and profile now. Actual export digests can only
    # be sealed after the guest returns its baseline and its wire acknowledgements.
    profile = parse(data["target.json"])
    schema = dict(desired, target=profile, baseline_sha256="0"*64, journal_sha256="0"*64)
    blob = encoded(schema)
    imported.contract(blob, digest(blob))
    need(type(app["base"]) is int and all(app[k] == desired[k] for k in ("gateway", "release", "base")),
         "publisher gateway, release or baseline revision differs from the operator request")
    seed = app["seed"]
    imported.valid_values(seed)
    need(all(v is not None for v in seed.values()), "seed only present settings")
    if external:
        need(type(app["client_id"]) is str and re.fullmatch(r"[A-Za-z0-9]{1,23}", app["client_id"]),
             "approve an alphanumeric MQTT client ID of 1..23 characters")
        need(set(seed) <= set(desired["required"]), "baseline topics exceed approved scope")
        return app, desired, profile
    changes = app["changes"]
    base, tip = desired["base"], desired["tip"]
    need(type(changes) is list and len(changes) == tip - base,
         "publisher must supply exactly revisions %d through %d; review the independent watermark" %
         (base + 1, tip))
    final = {}
    for rev, event in enumerate(changes, base + 1):
        exact(event, "seq op topic value")
        need(type(event["seq"]) is int and event["seq"] == rev, "expected revision %d" % rev)
        topic, value = event["topic"], event["value"]
        need(isinstance(topic, str), "topic must be a string at revision %d" % rev)
        imported.valid_values({topic: value})
        need(event["op"] == ("delete" if value is None else "put"),
             "use put with a value or delete with null at revision %d" % rev)
        final[topic] = value
    need(set(seed) | set(final) == set(desired["required"]),
         "list every seed and change topic in the independent requirements, with no extras")
    for topic, wanted in desired["required"].items():
        if wanted is None:
            need(topic in final and final[topic] is None, topic + ": final deletion must be explicit")
    return app, desired, profile


def preflight(args):
    data = {name: read(path, 65536) for name, path in zip(INPUTS, (args.publisher, args.requirements, args.target))}
    app, desired, profile = validate(data)
    external = "client_id" in app
    if args.mode != "preflight":
        need((args.mode == "observe") == external,
             "use observe with a client_id profile, publish with a scripted changes profile")
    if args.guest is not None:
        check_host(args.guest)
        imported.check_guest(args.guest, profile)
    if args.mode == "preflight":
        print("INPUT CHECK ONLY | " + app["gateway"] + " / " + app["release"])
        print("Revisions %d..%d | %d settings | %s to %s" %
              (app["base"] + 1, desired["tip"], len(desired["required"]),
               app["source"]["version"], desired["destination"]))
        print(LIMITS)
        if external:
            print("OBSERVE: one local MQTT 3.1.1 client, ID %s, clean session, keepalive 60." %
                  app["client_id"])
            print("Retain QoS 1; fresh packet IDs 1..%d; empty payload deletes. Clean DISCONNECT required." %
                  (desired["tip"] - app["base"]))
        else:
            print("Explicit deletes use null in the publisher file.")
        print("QEMU, flat image and image hashes checked." if args.guest is not None
              else "No guest specified: host and image not checked.")
        print("Need a dedicated QNX 8 x86pc shell and two compatible Mosquitto slots.")
        print("GNU awk TCP sockets, timeout, broker hashes and delivery checked only at run time.")
        print("Input SHA256:", identity(data))
    return data


def retained(q, topics, marker, value):
    state = q.observations({"witness": marker, "required": dict.fromkeys([*topics, marker])})
    need(state.pop(marker) == value, "wrong source liveness control after restart")
    return state


def wire_record(app, event, exchange):
    """Export actual wire bytes only, not packets built from the intended setting."""
    tx = base64.b64decode(exchange["request"], validate=True)
    rx = base64.b64decode(exchange["response"], validate=True)
    need(tx[0] == 0x10 and tx[1] < 128 and rx[:4] == b"\x20\x02\0\0", "invalid publisher session")
    row = {"gateway": app["gateway"], "release": app["release"], "seq": event["seq"],
           "op": event["op"], "publish_hex": tx[2+tx[1]:].hex(), "puback_hex": rx[4:].hex()}
    _, decoded = imported.decode(row)
    need(decoded == (event["topic"], event["value"]), "publisher stream and actual export disagree")
    return encoded(row) + b"\n"


def workflow(q, data, origin, launch=None, publisher_timeout=None):
    app, desired, profile = validate(data)
    req = parse(data["request.json"])
    q.channel(req, "nonce inputs")
    need(pin(req["nonce"]) and req["inputs"] == identity({name: data[name] for name in INPUTS}),
         "source inputs changed after preflight")
    binding = digest(encoded(req))
    q.target = profile
    q.setup(binding)
    line = q.command("$bin/verify-sha dgst -sha256 $bin/mosquitto-v2")
    need(line and line.split()[-1] == app["source"]["broker_sha256"],
         "source broker differs from the approved publisher profile")
    q.publisher_slot = app["source"]
    marker, control = "rpctl/" + binding[:12], "source" + binding[-6:]
    with q.broker(OLD):
        for key, value in app["seed"].items():
            q.put(key, value)
        q.put(marker, control)
    with q.broker(OLD):
        initial = retained(q, app["seed"], marker, control)
    need(initial == app["seed"], "baseline subscriber readback differs from the seeded settings")
    baseline = encoded(dict(gateway=app["gateway"], release=app["release"],
                            base=app["base"], values=initial)) + b"\n"
    anchor = describe(req, q.checkpoint("state.db"))
    with q.broker(NEW):
        if "client_id" in app:
            actual, packets, last = client.capture(
                q, app, desired, origin, anchor, data.get("journal.jsonl"), launch,
                connect_timeout=publisher_timeout)
        else:
            packets, last = application_writes(q, origin, app, anchor)
            ledger = read(origin/"journal.jsonl", 65536) if q.live else data["journal.jsonl"]
            actual = journal(ledger, app, packets, anchor, last)
    export = b"".join(wire_record(app, change, packet) for change, packet in zip(actual, packets))
    # A separate checkpoint read checks source persistence, not destination eligibility.
    expected = dict(initial)
    for event in actual:
        expected[event["topic"]] = event["value"]
    with q.broker(NEW):
        observed = retained(q, expected, marker, control)
    need(expected == observed, "published updates did not survive the source restart")
    need(q.command("echo EXPORTED=" + last) == "EXPORTED=" + last, "incomplete source stream")
    need(q.offset == len(q.records), "extra source serial records")
    frozen = imported.frozen(data["requirements.json"], data["target.json"], baseline, export)
    return dict(zip(EXPORTS, (baseline, export, frozen)))


def source_files(directory):
    origin = directory/"source"
    require_evidence_entries(origin, SOURCE, "Publisher source evidence")
    return {n: read(origin/n, 1000000 if n == "serial.jsonl" else 65536) for n in SOURCE}


def readback(data, origin):
    events = [parse(row) for row in data["serial.jsonl"].splitlines()]
    return workflow(Capture(events), data, origin)


def verify(directory, expected, quiet=False):
    data = source_files(directory)
    need(pin(expected) and identity(data) == expected, "wrong publisher source receipt")
    generated = readback(data, directory/"source")
    for name, blob in generated.items():
        need(read(directory/name, 65536) == blob, "export differs from recorded source: " + name)
    if not quiet:
        show(data, generated)
    return data, generated


def show(data, emitted):
    app, desired, _ = validate(data)
    print("SOURCE EVIDENCE ONLY | no rollback verdict")
    if "client_id" in app:
        print("Local publisher frames and actual guest replies matched. Revisions follow arrival order.")
    print("%d settings read from the baseline; %d acknowledged changes through revision %d." %
          (len(app["seed"]), desired["tip"]-app["base"], desired["tip"]))
    print("Source receipt SHA256:", identity(data))
    print("Contract SHA256:", digest(emitted["contract.json"]))


def capture(args, launch=None):
    data = preflight(args)
    need(pin(args.pin) and identity(data) == args.pin, "publisher inputs changed since preflight")
    timeout = getattr(args, "publisher_timeout_seconds", None)
    publisher_limit(timeout)
    need(timeout is None or (launch is not None and "client_id" in parse(data["writer.json"])),
         "publisher process timeout is only for a launched trusted local publisher")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    origin = args.out/"source"
    origin.mkdir(mode=0o700)
    data["request.json"] = encoded({"channel": CHANNEL, "nonce": secrets.token_hex(32), "inputs": args.pin}) + b"\n"
    for name, raw in data.items():
        save(origin/name, raw)
    with capture_interruptions(args.out, "native-guest", "publisher-capture"), boot_guest(args.guest) as q:
        try:
            emitted = workflow(q, data, origin, launch, publisher_timeout=timeout)
        finally:
            save(origin/"serial.jsonl", b"".join(encoded(r) + b"\n" for r in q.records))
    imported.check_guest(args.guest, parse(data["target.json"]))
    saved = source_files(args.out)
    need(readback(saved, origin) == emitted, "recorded source differs from the observed export")
    # No usable contract is written before *all* acknowledgements and readbacks succeed.
    for name in EXPORTS:
        save(args.out/name, emitted[name])
    receipt = identity(saved)
    verify(args.out, receipt, quiet=launch is not None)
    return receipt, emitted
