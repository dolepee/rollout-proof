"""Two-stage operator workflow; executable paths always come from explicit CLI flags."""
from argparse import Namespace
import json
from pathlib import Path
import shlex
import stat
import tempfile

from . import hostapp, readback, shared, shared_app
from .contract import digest, exact, need, parse
from .diagnostics import MARKER
from .engine import save

SCHEMA = "qnx-host-rehearsal-job/1"


def profiles(path):
    job = parse(readback.snapshot(path, limit=16384))
    exact(job, "schema station audit")
    need(job["schema"] == SCHEMA, "unsupported rehearsal job; use " + SCHEMA)
    observe = dict(schema=readback.PROFILE)
    invoke = dict(schema=hostapp.PROFILE_SCHEMA)
    for role in shared_app.ROLES:
        fields = "read before argv" + (" expected" if role == "station" else "")
        exact(job[role], fields)
        invoke[role] = job[role]["argv"]
        observe[role] = {k: v for k, v in job[role].items() if k != "argv"}
    return readback.roles(observe, require_baseline=False), hostapp.invocation_shape(invoke)


def prepared(args, broker, observe, invoke):
    hostapp.require_streams(broker["streams"])
    _, by_role = hostapp.app_arguments(args)
    paths = hostapp.source_paths(args, any(by_role.values()))
    runner = hostapp.runner_approval({key: digest(hostapp.entry_bytes(path)) for key, path in paths.items()},
                                     digest(shared.canonical(invoke)))
    states = readback.state_paths(args)
    policy = readback.observed_policy(observe, states, require_baseline=False)
    result = shared_app.preparation(broker, policy, runner)
    args.session.mkdir(mode=0o700, parents=True, exist_ok=False)
    approval = args.session/"approval"
    approval.mkdir(mode=0o700)
    save(approval/"request.json", shared.canonical(result["request"]))
    summary = dict(apps={key: str(path.resolve()) for key, path in paths.items()},
                   states={key: str(path.resolve()) for key, path in states.items()},
                   invocation={role: invoke[role] for role in shared_app.ROLES},
                   readbacks={role: observe[role]["read"] for role in shared_app.ROLES})
    if args.json:
        print(json.dumps(dict(result, review=summary), sort_keys=True))
    else:
        print("PREPARED ONLY | no application ran")
        print("Requested broker plan:", broker["plan"], "| independently pinned result:", broker["result"])
        for label, group in (("Trusted app files", summary["apps"]), ("Starting state files", summary["states"]),
                             ("Ordered invocation per role", summary["invocation"]),
                             ("Independent readback per role", summary["readbacks"]), ("Proposed starting state and requirements", policy),
                             ("App and runtime SHA256 pins", runner), ("Required audit history", broker["audit_history"])):
            print(label + ":", json.dumps(group, sort_keys=True))
        print("Review the local source files, arguments, starting snapshots and expected values before approval.")
        print("Approved run to use only after that review: --approve-app-run", result["app_run"])
    return 0


def require_unused_capture(read_dir, pins_path):
    """Refuse every existing capture path without reading or removing its contents."""
    def mode(path):
        try:
            return path.lstat().st_mode
        except FileNotFoundError:
            return 0

    recovery = "leave this folder unchanged, run --prepare with a fresh --session, then approve the new run"
    if mode(read_dir.parent/MARKER):
        raise ValueError("this session has unsealed or partial evidence; " + recovery)
    read_mode, pins_mode = mode(read_dir), mode(pins_path)
    if not read_mode and not pins_mode:
        return
    if stat.S_ISDIR(read_mode) and stat.S_ISREG(pins_mode) and all(
            stat.S_ISREG(mode(read_dir/(role + ".json"))) for role in shared_app.ROLES):
        raise ValueError("readback files and receipt pins are already present; retry does not verify them; " + recovery)
    raise ValueError("this session has unsealed or partial evidence; " + recovery)


def approved_run(args, broker, observe, invoke):
    request = args.session/"approval/request.json"
    app_run = args.approve_app_run
    task = shared_app.pinned(request, app_run)
    shared_app.scope(task)
    need(task["schema"] == shared_app.PROFILED_SCHEMA and task["broker"] == broker,
         "approval belongs to a different job, broker plan, receipt or checkpoint")
    need(digest(shared.canonical(invoke)) == task["runner"]["invocation_sha256"],
         "job arguments changed after approval; prepare a new run")
    for role in shared_app.ROLES:
        cfg, saved = observe[role], task["policy"][role]
        need(readback.identity(role, cfg) == saved["observer"] and cfg["before"] == saved["before"]
             and (role != "station" or cfg["expected"] == saved["expected"]),
             "job readback or required value changed after approval; prepare a new run")
        cfg["baseline"] = saved["baseline"]
    read_dir = args.session/"readbacks"
    pins_path = args.session/"receipt-pins.json"
    require_unused_capture(read_dir, pins_path)

    # The explicit operator job (not the request or a receipt) supplies the
    # bounded argument profile. Pass its pinned encoding to the ordinary capture.
    with tempfile.TemporaryDirectory(prefix="rollout-guided-") as tmp:
        root = Path(tmp)
        rp, ip = root/"readbacks.json", root/"invocation.json"
        save(rp, shared.canonical(observe))
        save(ip, shared.canonical(invoke))
        capture = Namespace(**vars(args), app_request=request, app_run=app_run,
                            readback_profile=rp, invocation_profile=ip, out=read_dir,
                            interruption_dir=args.session)
        actual, recorded = readback.record(capture)
    if recorded is None:
        return shared_app.report(args, actual, 2, {"broker": "requested broker plan held; no observations captured"})
    checks = {}
    for role, receipt in recorded["receipts"].items():
        checks[role] = read_dir/(role + ".json")
        checks[role+"_receipt"] = receipt
    # This verifies the two records we just obtained. The file contains pins,
    # not a verdict or approval, and can travel with the records for offline review.
    save(pins_path, shared.canonical(dict(app_run=app_run, receipts=recorded["receipts"])))
    status = shared_app.verify(Namespace(**vars(args), app_request=request, app_run=app_run, **checks))
    if not args.json and status in (0, 2):
        offline_instructions(args, app_run, recorded["receipts"])
    return status


def offline_instructions(args, app_run, receipts):
    session = str(args.session)
    print("Saved approval:", json.dumps(str(args.session / "approval/request.json")))
    print("Saved readbacks:", json.dumps(str(args.session / "readbacks")))
    print("Saved receipt pins:", json.dumps(str(args.session / "receipt-pins.json")))
    print("For offline verification, keep your original broker pins and set record and trial")
    print("to the separately approved source and trial directories. No app or job is needed.")
    if session.isascii() and session.isprintable():
        print("session=" + shlex.quote(session))
    else:
        print("Set session to the saved evidence folder shown above.")
    lines = (
        'python3 rollback.py check-shared-app --record="$record" --trial="$trial"',
        "  --plan " + args.plan + " --receipt " + args.receipt,
        "  --run " + args.run + " --result " + args.result,
        '  --app-request="$session/approval/request.json" --app-run ' + app_run,
        '  --station="$session/readbacks/station.json" --station-receipt ' + receipts["station"],
        '  --audit="$session/readbacks/audit.json" --audit-receipt ' + receipts["audit"],
    )
    print((" " + chr(92) + "\n").join(lines))


def rehearse(args):
    broker, blocked = shared_app.context(args)
    if blocked:
        return shared_app.report(args, broker, 2, {"broker": "requested broker plan held; no job or app opened"})
    need(all(not args.session.resolve().is_relative_to(p.resolve()) for p in (args.record, args.trial)),
         "keep the rehearsal folder separate from broker and source evidence")
    if args.prepare:
        need(not args.session.exists() and not args.session.is_symlink(), "use a new rehearsal folder")
    else:
        need(args.session.is_dir() and not args.session.is_symlink(), "use the review folder from --prepare")
    observe, invoke = profiles(args.job)
    if args.prepare:
        return prepared(args, broker, observe, invoke)
    return approved_run(args, broker, observe, invoke)
