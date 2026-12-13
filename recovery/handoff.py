"""Two bounded, serial handoffs of a replaceable setting. Never deploy."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import tempfile

from . import effect, gate, guest, imported, returning
from .contract import OLD, digest, encoded, exact, need, parse, pin, read
from .engine import save

SCHEMA = "qnx-handoff/1"
ORDERS = ("A-then-B", "B-then-A")
PLANS = ("session-journal", "session-latest")
SLOTS = ("A", "B")
FILES = ("application", "driver", "check", "cache_a", "cache_b")


def validate(policy, primary, publisher, desired, baseline, journal):
    exact(policy, "rule gateway release base tip workers")
    need(policy["rule"] == "at-most-one", "only at-most-one is supported")
    need(all(policy[k] == desired[k] for k in ("gateway", "release", "base", "tip"))
         and all(type(policy[k]) is int for k in ("base", "tip")), "wrong release window")
    workers = policy["workers"]
    exact(workers, "A B")
    clients = {}
    for slot in SLOTS:
        w = workers[slot]
        exact(w, "client_id topic semantics queue_at_backup first active inactive before target")
        need(w["before"] in ("active", "inactive") and w["target"] in ("active", "inactive"),
             "declare initial and target roles")
        for label in ("active", "inactive"):
            value = w[label]
            need(type(value) is str and 0 < len(value.encode()) <= effect.OUTPUT,
                 "need a nonempty bounded readback for each role")
        need(w["active"] != w["inactive"], "ambiguous readback")
        client = {k: w[k] for k in ("client_id", "topic", "semantics", "queue_at_backup", "first")}
        client.update({k: policy[k] for k in ("gateway", "release", "base", "tip")})
        client["schema"] = "qnx-return/2"
        returning.validate(client, "session-journal", desired, publisher, baseline)
        returning.strategies(client, journal)  # Also checks updates, deletions and delivery limits.
        clients[slot] = client
    need(clients["A"] == primary, "worker A must match the original witnessed client")
    for key in ("client_id", "topic"):
        need(clients["A"][key] != clients["B"][key], "need two distinct clients and topics")
    need(any(w["target"] == "inactive" for w in workers.values()), "targets contradict at-most-one")
    return clients


def context(task, record):
    exact(task, "schema nonce gate plan order policy files")
    need(task["schema"] == SCHEMA and pin(task["nonce"]) and pin(task["gate"])
         and task["plan"] in PLANS and task["order"] in (*ORDERS, "both"), "invalid handoff request")
    files = task["files"]
    exact(files, "version " + " ".join(FILES))
    effect.profile(files["version"])
    need(all(pin(files[k]) for k in FILES), "invalid application fingerprint")
    p, rows, _, _ = gate.verify(record, task["gate"], task["plan"])
    root = record / "export"
    baseline, events = imported.imported(p, read(root / "baseline.json", 65536),
                                       read(root / "journal.jsonl", 65536))
    envelope = read(record / "gate.json")
    need(digest(envelope) == task["gate"], "changed gate")
    writer = parse(read(root / "source" / "writer.json", 65536))
    clients = validate(task["policy"], parse(envelope)["returning"], writer["client_id"], p, baseline, events)
    # Use precisely the original plan. Never compact B because A allowed compaction.
    writes = returning.strategies(clients["A"], events)[task["plan"]]
    return p, baseline, writes, clients, rows[task["plan"]]


def fingerprints(version, *, application, driver, check, cache_a, cache_b):
    files = effect.profile(version, application=application, driver=driver, check=check)
    need(not Path(cache_a).samefile(cache_b), "supply independent worker files")
    return dict(files, cache_a=effect.artifact(cache_a, "cache"), cache_b=effect.artifact(cache_b, "cache"))


def prepare(args):
    files = fingerprints(args.version, **{k: getattr(args, k) for k in FILES})
    task = dict(schema=SCHEMA, nonce=secrets.token_hex(32), gate=args.receipt, plan=args.plan,
                order=args.order, policy=parse(read(args.policy, 65536)), files=files)
    context(task, args.record)
    raw = encoded(task) + b"\n"
    need(not args.out.resolve().is_relative_to(args.record.resolve()), "keep trials outside the broker record")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(args.out / "request.json", raw)
    print("PREPARED ONLY | inspect the approved gate, worker roles and application files")
    print(encoded(task).decode())
    print("Run SHA256:", digest(raw))
    print("No application has run. Launch your trusted driver separately after review.")
    return 0


def request(trial, run, closed=False):
    names = {"request.json", "result.json"} if closed else {"request.json"}
    need(trial.is_dir() and not trial.is_symlink() and {p.name for p in trial.iterdir()} == names,
         "missing, reused or unexpected handoff files")
    raw = read(trial / "request.json", 131072)
    need(pin(run) and digest(raw) == run, "different handoff run or policy")
    task = parse(raw)
    need(encoded(task) + b"\n" == raw, "noncanonical handoff request")
    return task


class Readbacks:
    """One observation chain across both arms. Guest markers witness the host's order."""

    def __init__(self, q, task, run, checkpoint, samples, driver):
        self.q, self.workers, self.files = q, task["policy"]["workers"], task["files"]
        self.samples, self.driver = samples, driver
        self.chain = digest(encoded([run, checkpoint]))
        self.index, self.seen = 0, {}

    @contextmanager
    def copies(self):
        if not self.q.live:
            yield None
            return
        with tempfile.TemporaryDirectory() as root:
            paths = {}
            for slot in SLOTS:
                folder = Path(root) / slot
                folder.mkdir()
                paths[slot] = folder / "state"
                save(paths[slot], self.driver["seeds"][slot])
            yield paths

    def step(self, paths, order, actor, payload, previous):
        if self.q.live:
            if payload is not None:
                need(self.driver["apply"](paths[actor], payload.encode()) is None, "expected a closed commit")
            pair = {k: effect.sample(paths[k], self.driver["inspect"]) for k in SLOTS}
        else:
            need(self.index < len(self.samples), "missing joint observation")
            entry = self.samples[self.index]
            exact(entry, "binding pair")
            pair = entry["pair"]
            exact(pair, "A B")
        roles = {}
        for slot, worker in self.workers.items():
            sample = pair[slot]
            exact(sample, "state output confirm")
            state, output = sample["state"], sample["output"]
            labels = {worker[k].encode().hex(): k for k in ("active", "inactive")}
            need(pin(state) and type(output) is str and output in labels, "unclassified or missing application state")
            observed = digest(bytes.fromhex(output))
            need(observed == sample["confirm"] == self.seen.setdefault(state, observed),
                 "contradictory observation for the same file")
            roles[slot] = labels[output]
            if previous is None:
                need(state == self.files["cache_" + slot.lower()] and roles[slot] == worker["before"],
                     "starting file or role differs from the approved worker")
            elif slot != actor:
                need(previous[slot] == sample, "unexplained change to the other worker or final reopen")
        self.chain = digest(encoded([self.chain, self.index, order, actor, payload, pair]))
        if self.q.live:
            self.samples.append(dict(binding=self.chain, pair=pair))
        else:
            need(entry["binding"] == self.chain, "wrong worker, result, order or checkpoint")
        self.index += 1
        marker = "HOST_STEP=" + self.chain
        need(self.q.command("echo " + marker) == marker, "missing joint step marker")
        return pair, roles


def arm(q, order, observer, clients, writes, queued, original):
    steps, failures = [], []
    last = None
    if original["errors"]:
        failures.append("the requested individual gate already held")
    with observer.copies() as paths:
        def sample(actor, payload=None):
            nonlocal last
            last, roles = observer.step(paths, order, actor, payload, last)
            if all(roles[k] == "active" for k in SLOTS):
                failures.append("both active at step %d (%s)" % (len(steps), actor))
            if actor in SLOTS and roles[actor] != observer.workers[actor]["target"]:
                failures.append("worker %s saved the wrong role at step %d" % (actor, len(steps)))
            steps.append(dict(actor=actor, roles=roles))

        sample("start")
        delivered = {}
        for slot in (order[0], order[-1]):
            client = clients[slot]
            resumed, messages = returning.observe(q, client, writes, queued[slot])
            need(resumed, "missing required session; cannot witness both workers")
            if slot == "A":
                need(messages == original["returning"]["delivered"], "worker A differs from the verified gate")
            issue = returning.assess(client, resumed, messages)
            if issue:
                failures.append(slot + ": " + issue)
            delivered[slot] = messages
            for value in messages:
                sample(slot, value)
        sample("reopen")
    return dict(steps=steps, delivered=delivered, failures=failures, status="HOLD" if failures else "PASS")


def rehearse(q, task, run, source, samples, driver=None):
    p, baseline, writes, clients, original = source
    q.target, q.socket = p["target"], True
    q.setup(run)
    q.withdrawn = True
    with q.broker(OLD):
        for topic, value in baseline.items():
            q.put(topic, value)
        for client in clients.values():
            returning.enroll(q, client, baseline)
        for client in clients.values():
            if client["queue_at_backup"] == "pending-seed":
                q.put(client["topic"], baseline[client["topic"]])
    q.command("cp state.db v1.bak && cmp state.db v1.bak")
    backup = q.checkpoint("v1.bak")

    def restore(name, fingerprint):
        q.command("cp %s state.db && cmp %s state.db" % (name, name))
        need(q.checkpoint("state.db") == fingerprint, "different restored checkpoint")

    restore("v1.bak", backup)
    with q.broker(OLD):
        queued = {k: returning.probe(q, clients[k], baseline, p["required"]) for k in SLOTS}
    q.command("mv state.db probed.db")
    restore("v1.bak", backup)
    marker = "rpctl/" + run[:12]
    with q.broker(OLD):
        for topic, value in writes:
            q.put(topic, value)
        q.put(marker, run)
    q.command("mv state.db v2.saved")
    checkpoint = q.checkpoint("v2.saved")
    wanted = {**p["required"], marker: run}

    def retained():
        actual = q.observations(dict(witness=marker, required=wanted))
        need(actual.pop(marker) == run, "missing restart control")
        return actual

    observer = Readbacks(q, task, run, checkpoint, samples, driver)
    results = {}
    for order in ORDERS:
        restore("v2.saved", checkpoint)
        with q.broker(OLD):
            state = retained()
            row = arm(q, order, observer, clients, writes, queued, original)
            need(retained() == state, "retained settings changed during handoff")
            if state != p["required"]:
                row["failures"].append("retained settings do not match")
                row["status"] = "HOLD"
            results[order] = row
        q.command("mv state.db " + order + ".db")
    need(q.checkpoint("v1.bak") == backup and q.checkpoint("v2.saved") == checkpoint, "checkpoint changed")
    need(q.command("echo CLOSED=" + observer.chain) == "CLOSED=" + observer.chain,
         "missing handoff closure")
    need(observer.index == len(samples) and q.offset == len(q.records), "unexpected extra observations")
    return dict(backup=backup, checkpoint=checkpoint, queued=queued, results=results)


def replay(task, run, source, result):
    exact(result, "schema run samples serial")
    need(result["schema"] == SCHEMA and result["run"] == run, "different or stale result")
    need(type(result["samples"]) is list and type(result["serial"]) is list, "invalid observation record")
    return rehearse(guest.Capture(result["serial"]), task, run, source, result["samples"])


def observe(trial, run, *, record, image, driver, application, check, cache_a, cache_b, apply, inspect):
    """Only the operator's separately reviewed local driver calls this function."""
    trial, record, image = map(Path, (trial, record, image))
    task = request(trial, run)
    source = context(task, record)
    profile = source[0]["target"]

    def preflight():
        files = fingerprints(task["files"]["version"], driver=driver, application=application,
                             check=check, cache_a=cache_a, cache_b=cache_b)
        need(files == task["files"], "different driver, app, checker or worker files")
        imported.check_guest(image, profile)

    preflight()
    local = dict(apply=apply, inspect=inspect, seeds=dict(A=effect.file_bytes(cache_a), B=effect.file_bytes(cache_b)))
    samples = []
    # Reserve this attempt before boot. A failed attempt leaves an unusable
    # empty result, never a request another invocation can silently retry.
    with (trial / "result.json").open("xb") as sink:
        with guest.boot_guest(image) as q:
            actual = rehearse(q, task, run, source, samples, local)
        preflight()
        need(request(trial, run, closed=True) == task, "changed request")
        result = dict(schema=SCHEMA, run=run, samples=samples, serial=q.records)
        need(replay(task, run, context(task, record), result) == actual, "live and replay outcomes differ")
        raw = encoded(result) + b"\n"
        need(len(raw) <= 4 * effect.LIMIT, "handoff exceeded the bounded recording size")
        sink.write(raw)
        sink.flush()
        os.fsync(sink.fileno())
    return digest(raw)


def verify(args):
    task = request(args.trial, args.run, closed=True)
    need((task["gate"], task["plan"], task["order"]) == (args.receipt, args.plan, args.order),
         "different gate, plan or requested order")
    source = context(task, args.record)
    raw = read(args.trial / "result.json", 4 * effect.LIMIT)
    need(pin(args.result) and digest(raw) == args.result, "different handoff result")
    result = parse(raw)
    need(encoded(result) + b"\n" == raw, "noncanonical handoff result")
    facts = replay(task, args.run, source, result)
    required = ORDERS if args.order == "both" else (args.order,)
    status = 2 if any(facts["results"][k]["failures"] for k in required) else 0
    if args.json:
        print(json.dumps(dict(**facts, status=status, order=args.order, plan=args.plan,
                              policy=task["policy"], qualified=None if status else args.order,
                              deployment=False), sort_keys=True))
    else:
        print("QNX RECONNECT + HOST FILE OBSERVATIONS | at most one active")
        for slot in SLOTS:
            w = task["policy"]["workers"][slot]
            print(slot, w["client_id"], w["topic"])
        for order, row in facts["results"].items():
            trace = ["+".join(k for k in SLOTS if s["roles"][k] == "active") or "none" for s in row["steps"]]
            print(order, "|", row["status"], "| active:", " > ".join(trace))
            for reason in row["failures"]:
                print(" ", reason)
        print("Requested:", args.order, "|", "HOLD (exit 2)" if status else "QUALIFIED IN REHEARSAL (exit 0)")
        if not status and any(row["failures"] for row in facts["results"].values()):
            print("Only this serial order passed. Do not infer that uncontrolled reconnects are safe.")
        print("Observed file boundaries only. No concurrency, live device or deployment guarantee.")
    return status
