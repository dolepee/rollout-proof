"""One explicit plan. Two isolated QNX boots. No deployment or approval by inference."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from . import imported, publisher, returning
from .contract import digest, encoded, exact, need, parse, pin, read, require_evidence_entries
from .diagnostics import Interrupted
from .engine import identity, publisher_exit, publisher_limit, save
from .guest import check_host

PLANS = ("backup", "empty-changes", "backup-positive", "backup-journal") + returning.PLANS
PAHO = "6db9ba9b34ed5bc6b6e3812718c7e06e2fd7444540df2455d2c51bd58808feee"
SCHEMA = "qnx-gate/1"
RETURN_SCHEMA = "qnx-gate/2"


def launch_id(inputs, app, plan, client=None):
    if client is not None:
        return digest(encoded(dict(schema=RETURN_SCHEMA, inputs=inputs, app=app, paho=PAHO,
                                   plan=plan, returning=client)))
    return digest(encoded(dict(schema=SCHEMA, inputs=inputs, app=app, paho=PAHO, plan=plan)))


def approved(lock, index, value, prompt):
    """Never treat a freshly computed digest as authority to run the next stage."""
    if lock is not None:
        parts = lock.split(":")
        need(len(parts) == 2 and all(pin(v) for v in parts), "need a saved launch:contract lock")
        need(parts[index] == value, "approved " + ("launch" if not index else "contract") + " differs")
        return
    need(sys.stdin.isatty(), "review in a terminal first or supply a separately approved --lock")
    try:
        need(input("Type " + prompt + " to continue: ") == prompt, "operator declined " + prompt)
    except (EOFError, KeyboardInterrupt):
        raise ValueError("operator did not approve " + prompt) from None


@contextmanager
def start(app, wheel, path, timeout=None):
    # Execute exactly the reviewed script bytes, not a command from a config file.
    # Use an empty working directory and a pinned, private copy of the Paho wheel.
    # The application is trusted host code, not sandboxed by this launcher.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp, tempfile.TemporaryFile() as script:
        lib = Path(tmp).resolve() / "paho.whl"
        need(os.pathsep not in str(lib), "use a lab path without the Python path separator")
        save(lib, wheel)
        script.write(app)
        script.seek(0)
        limit = publisher_limit(timeout, 5)
        try:
            process = subprocess.Popen([sys.executable, "-BS", "-", str(path.resolve())], cwd=tmp,
                                       env={"PYTHONPATH": str(lib), "PYTHONIOENCODING": "utf-8"},
                                       stdin=script, stdout=subprocess.DEVNULL)
        except OSError:
            raise Interrupted("could not start the approved trusted local publisher; check Python and use fresh outputs",
                              "trusted-publisher", "publisher-launch", "could-not-start") from None
        with process as child:
            try:
                yield child
                publisher_exit(child, limit, "trusted-publisher")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()


def run(args):
    need(args.plan in PLANS, "choose an explicit recovery plan")
    lab = args.lab
    timeout = getattr(args, "publisher_timeout_seconds", None)
    publisher_limit(timeout)
    source = SimpleNamespace(mode="observe", publisher=args.publisher, requirements=args.requirements,
                             target=lab/"current/receipt.target.json", guest=lab/"source-guest",
                             out=args.out/"export", publisher_timeout_seconds=timeout)
    destination = lab/"destination-guest"
    need(not args.out.exists() and not args.out.is_symlink(), "choose a new private output directory")
    socket_path = (source.out/"publisher.sock").resolve()
    need(len(os.fsencode(socket_path)) < 100 and os.pathsep not in str(socket_path),
         "choose a shorter output path without the Python path separator")
    app = read(args.app, 1024*1024)
    try:
        wheel = read(lab/"paho.whl", 256*1024)
    except (ValueError, OSError):
        raise ValueError("missing or invalid Paho wheel: prepare paho.whl under --lab "
                         "(default build/paho.whl); see docs/observed-publisher.md, step 2. "
                         "Offline check-gate does not need a wheel.") from None
    need(digest(wheel) == PAHO, "wrong Paho 2.1.0 wheel SHA256; see docs/observed-publisher.md, step 2")
    data = publisher.preflight(source)
    profile, policy, target = publisher.validate(data)
    client = None
    if args.returning is not None:
        client = parse(read(args.returning))
        need(type(client) is dict, "expected a returning client policy")
    returning.validate(client, args.plan, policy, profile["client_id"], profile["seed"])
    check_host(destination)
    need(not source.guest.samefile(destination), "use two disposable guest directories")
    imported.check_guest(destination, target)
    source.pin = identity(data)
    launch = launch_id(source.pin, digest(app), args.plan, client)
    print("QNX LAB ONLY | %s / %s | requested: %s" % (policy["gateway"], policy["release"], args.plan))
    print("Mosquitto %s to %s | client %s | revisions %d through %d" %
          (profile["source"]["version"], target["version"], profile["client_id"],
           policy["base"] + 1, policy["tip"]))
    print("Topic: starting value => required after restart")
    for topic, wanted in policy["required"].items():
        before = json.dumps(profile["seed"][topic]) if topic in profile["seed"] else "absent"
        print(" ", topic + ":", before, "=>", "absent" if wanted is None else json.dumps(wanted))
    if client is not None:
        print("One returning client: %s | %s must deliver %s first and stay there." %
              (client["client_id"], client["topic"], json.dumps(client["first"])))
        if client.get("queue_at_backup") == "pending-seed":
            print("Lab queue at backup: one pending copy of the starting setting",
                  json.dumps(profile["seed"][client["topic"]]))
        else:
            print("Lab queue at backup: empty. This does not test existing queued settings.")
        print("Only later writes on this topic may collapse. Never discard a backlog, event or command.")
    print("Trusted local Python publisher:", ascii(str(args.app)))
    print("Check policy and SHA256s against your own records:")
    for label, value in (("Application", digest(app)), ("Source", profile["source"]["broker_sha256"]),
                         ("Destination", target["broker_sha256"]), ("Guest", target["ifs_sha256"]),
                         ("Disk", target["disk_sha256"])):
        print("  %-12s %s" % (label, value))
    approved(args.lock, 0, launch, "START")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    print("1/2 Observing publisher and checking source after restart...", flush=True)
    source_receipt, files = publisher.capture(source, launch=lambda path: start(app, wheel, path, timeout))
    contract = digest(files["contract.json"])
    desired = imported.contract(files["contract.json"], contract)
    _, events = imported.imported(desired, files["baseline.json"], files["journal.jsonl"])
    if client is not None:
        returning.strategies(client, events)  # Do not boot a destination for an unsupported sequence.
    print("Source restart verified. Acknowledged changes in arrival order:")
    for i, (topic, value) in enumerate(events, policy["base"] + 1):
        print(" ", i, topic, "DELETE" if value is None else "PUT " + json.dumps(value))
    print("Review the frozen contract:", source.out/"contract.json", "| SHA256:", contract)
    approved(args.lock, 1, contract, "REHEARSE")
    publisher.verify(source.out, source_receipt, quiet=True)
    print("2/2 Rehearsing recovery; checking fresh subscribers" +
          (" and the returning client..." if client else "..."), flush=True)
    _, _, trial = imported.capture(args.out/"trial", desired, contract, files["baseline.json"],
                                   files["journal.jsonl"], destination, args.plan, client)
    envelope = dict(schema=SCHEMA, plan=args.plan, app=digest(app), launch=launch,
                    source=source_receipt, contract=contract, trial=trial)
    if client is not None:
        envelope.update(schema=RETURN_SCHEMA, returning=client)
    record = encoded(envelope) + b"\n"
    save(args.out/"gate.json", record)
    return digest(record), launch + ":" + contract


def verify(directory, expected, plan):
    need(plan in PLANS, "choose an explicit recovery plan")
    require_evidence_entries(directory, {"gate.json", "export", "trial"}, "Gate evidence directory")
    export = directory/"export"
    require_evidence_entries(export, {"source", *publisher.EXPORTS}, "Gate source export")
    raw = read(directory/"gate.json")
    need(pin(expected) and digest(raw) == expected, "wrong gate receipt; use the separately saved SHA256")
    record = parse(raw)
    session = plan in returning.PLANS
    exact(record, "schema plan app launch source contract trial" + (" returning" if session else ""))
    need(record["schema"] == (RETURN_SCHEMA if session else SCHEMA) and record["plan"] == plan,
         "different gate or requested plan")
    client = record.get("returning")
    data, files = publisher.verify(export, record["source"], quiet=True)
    profile, policy, _ = publisher.validate(data)
    returning.validate(client, plan, policy, profile.get("client_id"), profile["seed"])
    inputs = identity({k: data[k] for k in publisher.INPUTS})
    need("client_id" in profile and pin(record["app"]) and
         launch_id(inputs, record["app"], plan, client) == record["launch"], "wrong publisher or input binding")
    contract = record["contract"]
    desired = imported.contract(files["contract.json"], contract)
    rows, selected = imported.verify(directory/"trial", desired, contract, record["trial"], plan, client)
    return desired, rows, selected, contract
