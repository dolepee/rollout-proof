"""Optional app-owner readback for one already qualified shared-topic rehearsal.

Preparation and offline verification never launch an application. The
optional host workflow separately records trusted local CLI execution and
independent readbacks. A pinned observation is not an attestation of honesty.
"""
import json
import secrets

from . import shared
from .contract import digest, encoded, exact, need, parse, pin, read
from .engine import save

SCHEMA = "qnx-shared-app/1"
LOCAL_SCHEMA = "qnx-shared-app-local/1"
PROFILED_SCHEMA = "qnx-shared-app-local/2"
ROLES = ("station", "audit")
LIMIT = 262144


def value(role, observed):
    def printable(s):
        return type(s) is str and s.isprintable() and 0 < len(s.encode()) <= 512

    if role == "station":
        need(printable(observed), "station readback must be one nonempty printable value")
    else:
        need(type(observed) is list and len(observed) <= 32 and all(printable(v) for v in observed),
             "audit readback must be a bounded ordered list of printable values")
    return observed


def context(args):
    task, source, facts = shared.evidence(args)
    row = facts["observations"][task["plan"]]
    broker = dict(source=task["source"], run=args.run, result=args.result, plan=task["plan"],
                  checkpoint=row["checkpoint_sha256"], contract=source.contract, topic=source.topic,
                  clients=dict(station=(task["station"]["replacement_id"] if not row["station_resumed"]
                                        else task["station"]["client_id"]), audit=task["audit"]["client_id"]),
                  streams={role: row[role] for role in ROLES}, audit_history=source.expected_audit)
    if task["schema"] in shared.OWNED_SCHEMAS:
        # Only evidence() may supply this binding. Never import backup state
        # here or accept a separately supplied summary of its delivery result.
        checkpoint = task["checkpoint"]
        dual_pending = task["schema"] == shared.DUAL_SCHEMA
        replacement = dual_pending and task["plan"] == shared.REPLACEMENT
        if dual_pending:
            need(facts["backup_sha256"] == checkpoint["sha256"] and row["audit_resumed"] is True and
                 row["station_resumed"] is (not replacement),
                 "owned dual-pending checkpoint must preserve the approved backup and required subscriptions")
        else:
            need(facts["backup_sha256"] == checkpoint["sha256"] and row["station_resumed"] and row["audit_resumed"],
                 "owned checkpoint must preserve the approved backup and both original subscriptions")
        if replacement:
            need(task["replacement_approval"] is not None and row["replacement_id_unused"] is True and
                 row["replacement_probe_checkpoint_sha256"] == broker["checkpoint"] and
                 pin(row["stopped_replacement_sha256"]) and row["old_station_pending"],
                 "owned replacement readback needs separately approved identity and preserved old-session evidence")
        broker["owned_checkpoint"] = dict(
            schema=task["schema"], backup_sha256=checkpoint["sha256"],
            facts_sha256=digest(shared.canonical(checkpoint["facts"])),
            initial_queues=facts["initial_queues"])
        if task["schema"] in (shared.BACKLOG_SCHEMA, shared.DUAL_SCHEMA):
            broker["owned_checkpoint"]["audit_prefix_sha256"] = task["audit_prefix"]["sha256"]
        if replacement:
            broker["owned_checkpoint"]["replacement"] = dict(
                approval_sha256=task["replacement_approval"]["sha256"], original_id=task["station"]["client_id"],
                new_id=broker["clients"]["station"], unused_on_checkpoint=broker["checkpoint"],
                parked_queue=row["old_station_pending"], preserved_sha256=row["stopped_replacement_sha256"])
    return broker, row["errors"]


def is_local(task):
    return type(task) is dict and task.get("schema") in (LOCAL_SCHEMA, PROFILED_SCHEMA)


def scope(task):
    unattended = is_local(task)
    exact(task, "schema nonce broker policy" + (" runner" if unattended else ""))
    need(task["schema"] in (SCHEMA, LOCAL_SCHEMA, PROFILED_SCHEMA) and pin(task["nonce"]),
         "bad application request")
    if unattended:
        from .hostapp import require_streams, scope as runner_scope
        runner_scope(task["runner"], task["schema"] == PROFILED_SCHEMA)
        need(type(task["broker"]) is dict, "invalid local app broker binding")
        require_streams(task["broker"]["streams"])
    p = task["policy"]
    exact(p, "station audit")
    for role in ROLES:
        row = p[role]
        fields = "observer baseline before" + (" expected" if role == "station" else "")
        exact(row, fields)
        need(pin(row["observer"]) and pin(row["baseline"]), "pin observer identity and approved starting snapshot")
        value(role, row["before"])
    value("station", p["station"]["expected"])
    need(len(p["audit"]["before"]) <= 16, "audit starting prefix needs at most 16 values")


def checkpoints(task, run, role):
    # Stable order even when two updates have identical payloads. These are
    # rendezvous IDs for an observer, never executable instructions.
    stream = task["broker"]["streams"][role]
    steps = [("before", None)] + [("commit", item) for item in stream] + [("reopen", None)]
    return [dict(stage=stage, payload=payload, step=digest(encoded(
        [run, role, i, stage, payload]))) for i, (stage, payload) in enumerate(steps)]


def pinned(path, expected):
    raw = read(path, LIMIT)
    need(pin(expected) and digest(raw) == expected, "application input differs from its saved pin")
    obj = parse(raw)
    need(shared.canonical(obj) == raw, "require canonical records")
    return obj


def short_value(value):
    # Escape before clipping so payload text cannot write terminal controls.
    rendered = json.dumps(value, ensure_ascii=True)
    return rendered if len(rendered) <= 96 else rendered[:76] + "... #" + digest(encoded(value))[:12]


def difference(role, actual, expected):
    if role == "station":
        return "saved %s, expected %s" % (short_value(actual), short_value(expected))
    first = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                 min(len(actual), len(expected)))
    detail = ["saved %d entries, expected %d" % (len(actual), len(expected))]
    if actual != expected:
        ours = short_value(actual[first]) if first < len(actual) else "<missing>"
        wanted = short_value(expected[first]) if first < len(expected) else "<no entry>"
        detail.append("entry %d: saved %s, expected %s" % (first + 1, ours, wanted))
    return "; ".join(detail)


def report(args, broker, status, errors, observed=None, policy=None, runner=None):
    result = dict(status=status, qualified=broker["plan"] if status == 0 else None, broker=broker,
                  errors=errors, app_run=getattr(args, "app_run", None), deployment=False)
    if observed is not None:
        result["readbacks"] = observed
        result["readback_receipts"] = {r: getattr(args, r + "_receipt") for r in ROLES}
    if runner is not None:
        result["host_runner"] = runner
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        if runner is not None:
            print("REHEARSAL APPLICATION READBACK | trusted host CLI on recorded QNX deliveries")
            entries = runner["entry_sha256"]
            if type(entries) is dict:
                for role in ROLES:
                    print(role.title() + " app SHA256:", entries[role])
            else:
                print("Local app SHA256:", entries)
            if "invocation_sha256" in runner:
                print("Invocation profile SHA256:", runner["invocation_sha256"])
        else:
            print("REHEARSAL APPLICATION READBACK | app-owner observations of recorded QNX deliveries")
        print("Requested:", broker["plan"], "| broker result:", broker["result"])
        if "owned_checkpoint" in broker:
            print("Stopped backup SHA256:", broker["owned_checkpoint"]["backup_sha256"],
                  "| post-replay checkpoint SHA256:", broker["checkpoint"])
        print("QUALIFIED IN REHEARSAL (exit 0)" if status == 0 else "HOLD (exit 2)")
        for role, reason in errors.items():
            if observed is None or not policy or role not in ROLES:
                print(role + ":", reason)
                continue
            first = reason[0]
            samples = observed[role]
            target = (policy["station"]["expected"] if role == "station" else
                      policy["audit"]["before"] + broker["audit_history"][:first])
            print("%s first mismatch at commit %d: %s" %
                  (role, first, difference(role, samples[first]["value"], target)))
            final = (policy["station"]["expected"] if role == "station" else
                     policy["audit"]["before"] + broker["audit_history"])
            reopened = samples[-1]["value"]
            print("%s after reopening%s: %s" % (role, " (now matches)" if reopened == final else "",
                                                  difference(role, reopened, final)))
        print("This is not native application execution, attribution or deployment authorization.")
    return status


def prepare(args):
    broker, blocked = context(args)
    if blocked:
        return report(args, broker, 2, {"broker": "requested broker plan held; no application request produced"})
    from .hostapp import app_arguments, approve
    from .readback import prepare_policy
    app, by_role = app_arguments(args)
    inv = getattr(args, "invocation_profile", None)
    pins_or_profile = (getattr(args, name, None) for name in (
        "trusted_app_sha256", "station_app_sha256", "audit_app_sha256", "invocation_profile_sha256"))
    runner = None
    if any(v is not None for v in (app, inv, *by_role.values(), *pins_or_profile)):
        need(getattr(args, "readback_profile", None) is not None,
             "unattended preparation needs a stock readback profile and explicitly trusted app source")
        runner = approve(args, broker["streams"])
    result = preparation(broker, prepare_policy(args), runner)
    root = args.out
    need(all(not root.resolve().is_relative_to(p.resolve()) for p in (args.trial, args.record)),
         "keep the application request separate from broker and source evidence")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(root/"request.json", shared.canonical(result["request"]))
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print("PREPARED ONLY | no application or guest ran")
        print(json.dumps(result, sort_keys=True))
        print("App Run SHA256:", result["app_run"])
    return 0


def preparation(broker, policy, runner=None):
    task = dict(schema=SCHEMA, nonce=secrets.token_hex(32), broker=broker, policy=policy)
    if runner is not None:
        task.update(schema=PROFILED_SCHEMA if "invocation_sha256" in runner else LOCAL_SCHEMA, runner=runner)
    scope(task)
    run = digest(shared.canonical(task))
    return dict(prepared=True, app_run=run, request=task,
                steps={r: checkpoints(task, run, r) for r in ROLES}, deployment=False)


def assess(task, run, role, obs):
    exact(obs, "schema run role observer samples")
    policy = task["policy"][role]
    need((obs["schema"], obs["run"], obs["role"], obs["observer"]) ==
         (task["schema"], run, role, policy["observer"]), "different app run, role or approved observer")
    steps = checkpoints(task, run, role)
    samples = obs["samples"]
    need(type(samples) is list and len(samples) == len(steps), "incomplete or extra readbacks")
    seen, last, out, failures = {}, None, [], []
    for n, (sample, step) in enumerate(zip(samples,steps)):
        local_commit = is_local(task) and step["stage"] == "commit"
        exact(sample, "step snapshot value" + (" exit_status" if local_commit else ""))
        if local_commit:
            need(type(sample["exit_status"]) is int and sample["exit_status"] == 0,
                 "missing successful synchronous local app exit")
        snapshot = sample["snapshot"]
        observed = value(role, sample["value"])
        need(pin(snapshot) and step["step"] == sample["step"], "wrong readback checkpoint or delivery position")
        fingerprint = digest(encoded(observed))
        need(seen.setdefault(snapshot, fingerprint) == fingerprint, "contradictory readback of the same saved state")
        if n == 0:
            need(snapshot == policy["baseline"] and observed == policy["before"], "wrong starting app state")
        elif step["stage"] == "reopen":
            need((snapshot, observed) == last, "final reopened state differs without a delivery")
        else:
            expected = (policy["expected"] if role == "station" else
                        policy["before"] + task["broker"]["audit_history"][:n])
            if observed != expected:
                failures.append(n)
        last = snapshot, observed
        out.append(dict(stage=step["stage"], **sample))
    return out, failures


def verify(args):
    broker, blocked = context(args)
    if blocked:
        return report(args, broker, 2, {"broker": "requested broker plan held; app observations cannot override it"})
    task = pinned(args.app_request, args.app_run)
    scope(task)
    need(task["broker"] == broker, "application request belongs to a different broker plan, receipt or checkpoint")
    readbacks, errors = {}, {}
    for role in ROLES:
        obs = pinned(getattr(args, role), getattr(args, role + "_receipt"))
        readbacks[role], fail = assess(task, args.app_run, role, obs)
        if fail:
            errors[role] = fail
    return report(args, broker, 2 if errors else 0, errors, readbacks, task["policy"], task.get("runner"))
