#!/usr/bin/env python3
"""A QNX release rehearsal, never a deployment command."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from recovery.contract import PLANS, need, parse, policy, read
from recovery import effect, gate, guided, handoff, hostapp, imported, inspection, publisher, readback, shared, shared_app
from recovery.engine import PUBLISHER_MAX as PUBLISHER_MAX_TIMEOUT, capture, verify

ROOT = Path(__file__).resolve().parent
DESK_SOURCE = "208bf8208740a7bf7608de09be020b7f99d713b0d2fa52dbc26189a999b5704c"
RECEIPT_SOURCE = "58c70dd4f711a82256e4203502c5dcd4a8f9a07aa59481387d966a88df505388"
EXAMPLES = {
    "receipt": ("8f01f34188e2469ec316b14e238aa854aa992066667a07744611ba1c8496e9d4",
                "4db330646642bddde46cc616aef4b9a03de868ff45d0d88af357386ed54d14d8"),
    "desk": ("59174a68f2427207c2a7136ed4c0723657514c782fcbf44fb12607de2a8732ae",
             "d408826ffc49bc8a278503bbe871ddd8d79a5b95f599c434f64bb2f2cb4076b4"),
    "packing": ("0697785522a1f4aacd2e6a6b7434bef66902d73cde752a4824fda2f0c6deba14",
                "01c72f0c5585b10960731a670ab3825fa51be18d2176be3a1923220480adea2b"),
    "packing-hold": ("87e1eb290d6bfb885062cc2caa15cbe9543db0743d8bbb79f2a0f7eef2760ef8",
                     "0085cc464caebe14611958b76201710fe241eef03734d1a9dd216e7efff23af8"),
    "line":  ("33be3c4698f255a23c3c359dd17780b544d78bd44dcf813ccc623c11f26a5b43",
              "b4dc9b80ca9a51a30dd5d38d966a63084c2a89c22c490833110bf70948ec0eda"),
    "field": ("28f096bb5a3a7823f2d24a98f3a3cc4fb5d4d43c3bfb3c7b369258150afcd751",
              "09228a6980b9e833778a4eaa5a52180ed9ffde1a684c68e7f7622f04da8894d2"),
}


class UsageError(Exception):
    pass


class GateParser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def explicitly_requests_json(argv):
    for word in argv:
        if word == "--":
            return False
        if word.split("=", 1)[0] in ("--json", "--timing-json"):
            return True
    return False


def usage_hint(message):
    # argparse may quote raw choices, paths and arguments. Only emit fixed hints.
    if message == "--app-timeout-seconds: execution only":
        return "--app-timeout-seconds is only for an approved execution; omit it with --prepare."
    if message.startswith("argument --app-timeout-seconds:"):
        return f"--app-timeout-seconds needs a whole number from 1 to {hostapp.MAX_TIMEOUT}."
    if message.startswith("argument --publisher-timeout-seconds:"):
        return f"--publisher-timeout-seconds needs a whole number from 1 to {PUBLISHER_MAX_TIMEOUT}."
    if message.startswith("the following arguments are required:"):
        reason = "missing required command or options"
    elif "invalid choice" in message:
        reason = "invalid choice for a command or option"
    elif message.startswith("unrecognized arguments:"):
        reason = "unrecognized or misplaced arguments"
    elif "expected one argument" in message:
        reason = "missing option value"
    else:
        reason = "invalid command arguments"
    return reason + "; use rollback.py --help, then add --help after the subcommand for its options."


def stop(as_json, message):
    if as_json:
        print(json.dumps({"status": 3, "qualified": None, "error": message, "deployment": False}))
    else:
        print("STOP: no qualifying evidence (exit 3):", message, file=sys.stderr)
    return 3


def app_timeout(value):
    if value.isascii() and value.isdecimal() and len(value) <= 2 and 1 <= int(value) <= hostapp.MAX_TIMEOUT:
        return int(value)
    raise argparse.ArgumentTypeError("outside the local app timeout range")


def publisher_timeout(value):
    if value.isascii() and value.isdecimal() and len(value) <= 2 and 1 <= int(value) <= PUBLISHER_MAX_TIMEOUT:
        return int(value)
    raise argparse.ArgumentTypeError("outside the launched publisher timeout range")


def evidence_json_options(parser):
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit the original machine-readable result")
    output.add_argument("--timing-json", action="store_true",
                        help="emit JSON with the origin and scope of guest timing")


def arguments(argv):
    parser = GateParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    cmd = sub.add_parser("check-host-preflight", allow_abbrev=False,
                         help="verify a pinned stock-host stopped-checkpoint decision offline")
    for name in ("approval", "probe", "reference", "observation"):
        cmd.add_argument("--" + name, type=Path, required=True)
    for name in ("approval", "reference", "observation"):
        cmd.add_argument("--" + name + "-pin", required=True, help="independently saved SHA256")
    cmd.add_argument("--case", choices=("reference", "rewritten"), required=True)
    cmd.add_argument("--json", action="store_true")
    for name, message in (("preflight", "check synthetic publisher inputs before boot"),
                          ("observe", "capture a real local MQTT client and broker acknowledgements"),
                          ("publish", "capture actual lab baseline and ordered acknowledgements")):
        app = sub.add_parser(name, help=message)
        app.set_defaults(json=False)
        for item in ("publisher", "requirements", "target"):
            app.add_argument("--" + item, type=Path, required=True)
        app.add_argument("--guest", type=Path, required=name in ("publish", "observe"))
        if name in ("publish", "observe"):
            app.add_argument("--pin", required=True, help="independently approved input digest")
            app.add_argument("--out", type=Path, required=True, help="a new capture directory")
    for mode, help_text in (("gate", "run one trusted publisher and test an exact recovery plan on two guests"),
                            ("check-gate", "recompute the exact gate decision from both receipts offline")):
        cmd = sub.add_parser(mode, help=help_text, allow_abbrev=False)
        cmd.add_argument("--plan", choices=gate.PLANS, required=True)
        if mode == "gate":
            cmd.set_defaults(json=False)
            cmd.add_argument("--lab", type=Path, default=Path("build"), help="prepared lab root (default: build)")
            cmd.add_argument("--publisher", type=Path, required=True, help="approved source profile and seed")
            cmd.add_argument("--requirements", type=Path, required=True, help="independent operator policy")
            cmd.add_argument("--returning", type=Path, help="independent durable settings subscriber policy")
            cmd.add_argument("--app", type=Path, required=True, help="trusted standalone Python publisher to execute")
            cmd.add_argument("--publisher-timeout-seconds", type=publisher_timeout,
                             help=f"launched publisher connection and shutdown waits, 1..{PUBLISHER_MAX_TIMEOUT}s")
            cmd.add_argument("--out", type=Path, required=True, help="a new private gate directory")
            cmd.add_argument("--lock", help="independently approved repeat lock, otherwise prompt twice")
        else:
            cmd.add_argument("--record", type=Path, required=True)
            cmd.add_argument("--receipt", required=True, help="independently saved gate receipt SHA256")
            evidence_json_options(cmd)
    for mode, text in (("app-plan", "pin an external readback to a witnessed returning-client gate"),
                       ("check-app", "verify the operator record and QNX deliveries, without running the app")):
        cmd = sub.add_parser(mode, help=text, allow_abbrev=False)
        cmd.add_argument("--record", type=Path, required=True)
        cmd.add_argument("--receipt", required=True, help="saved gate receipt SHA256")
        cmd.add_argument("--plan", choices=effect.PLANS, required=True)
        if mode == "app-plan":
            cmd.set_defaults(json=False)
            cmd.add_argument("--version", required=True, help="operator's application version label")
            for name in (*effect.ARTIFACTS, "before", "expected", "out"):
                cmd.add_argument("--" + name, type=Path, required=True)
        else:
            cmd.add_argument("--trial", type=Path, required=True)
            cmd.add_argument("--run", required=True, help="independently saved application run SHA256")
            cmd.add_argument("--result", required=True, help="independently saved driver result SHA256")
            cmd.add_argument("--json", action="store_true")
    for mode, text in (("handoff-plan", "pin two workers and an exclusive saved-state rule"),
                       ("check-handoff", "replay two serial worker orders from one checkpoint offline")):
        cmd = sub.add_parser(mode, help=text, allow_abbrev=False)
        cmd.add_argument("--record", type=Path, required=True)
        cmd.add_argument("--receipt", required=True, help="saved returning-client gate receipt SHA256")
        cmd.add_argument("--plan", choices=handoff.PLANS, required=True)
        cmd.add_argument("--order", choices=(*handoff.ORDERS, "both"), required=True)
        if mode == "handoff-plan":
            cmd.set_defaults(json=False)
            cmd.add_argument("--version", required=True)
            for item in (*handoff.FILES, "policy", "out"):
                cmd.add_argument("--" + item.replace("_", "-"), type=Path, required=True)
        else:
            cmd.add_argument("--trial", type=Path, required=True)
            cmd.add_argument("--run", required=True)
            cmd.add_argument("--result", required=True)
            cmd.add_argument("--json", action="store_true")
    for mode, message in (("shared-plan", "pin independent station and audit requirements for one topic"),
                          ("run-shared", "rehearse recovery plans in an isolated QNX guest"),
                          ("check-shared", "recompute the shared-topic decision offline")):
        cmd = sub.add_parser(mode, help=message, allow_abbrev=False)
        cmd.add_argument("--record", type=Path, required=True, help="verified source publisher export")
        cmd.add_argument("--receipt", required=True, help="independently saved source receipt SHA256")
        cmd.add_argument("--plan", choices=shared.PLANS, required=True)
        cmd.add_argument("--json", action="store_true")
        if mode == "shared-plan":
            for name in ("station", "audit", "out"):
                cmd.add_argument("--" + name, type=Path, required=True)
            cmd.add_argument("--checkpoint", type=Path, help="stopped operator-owned QNX lab checkpoint")
            cmd.add_argument("--checkpoint-pin", help="separately approved checkpoint SHA256")
            cmd.add_argument("--checkpoint-facts", type=Path, help="separately declared lab scope and initial queues")
            cmd.add_argument("--audit-prefix", type=Path, help="canonical independent ordered backlog for this approved backup")
            cmd.add_argument("--audit-prefix-pin", help="separately approved audit-prefix SHA256")
            cmd.add_argument("--dual-pending", action="store_true", help="opt in to two known nonempty queues in an owned lab backup")
            cmd.add_argument("--replacement-approval", type=Path, help="canonical operator permission for a specific clean replacement ID")
            cmd.add_argument("--replacement-approval-pin", help="separately approved replacement permission SHA256")
        else:
            cmd.add_argument("--trial", type=Path, required=True)
            cmd.add_argument("--run", required=True, help="independently approved run SHA256")
            if mode == "run-shared":
                cmd.add_argument("--guest", type=Path, required=True)
                cmd.add_argument("--checkpoint", type=Path, help="same approved checkpoint, opened read-only")
            else:
                cmd.add_argument("--result", required=True, help="independently saved result SHA256")
    for mode, message in (("shared-app-plan", "pin app-owner readbacks for one shared-topic broker decision"),
                          ("capture-shared-app", "read closed app snapshots with bounded built-in adapters"),
                          ("check-shared-app", "check two app-owner readbacks without executing callbacks")):
        cmd = sub.add_parser(mode, help=message, allow_abbrev=False)
        for name in ("record", "trial"):
            cmd.add_argument("--" + name, type=Path, required=True)
        cmd.add_argument("--plan", choices=shared.PLANS, required=True)
        for name in ("receipt", "run", "result"):
            cmd.add_argument("--" + name, required=True)
        cmd.add_argument("--json", action="store_true")
        if mode == "shared-app-plan":
            group = cmd.add_mutually_exclusive_group(required=True)
            group.add_argument("--policy", type=Path, help="independently supplied observer policy")
            group.add_argument("--readback-profile", type=Path, help="bounded stock reader and expected state")
            cmd.add_argument("--trusted-app-sha256", help="separately approved shared entry point hash")
            cmd.add_argument("--station-app-sha256", help="separately approved station entry point hash")
            cmd.add_argument("--audit-app-sha256", help="separately approved audit entry point hash")
            cmd.add_argument("--invocation-profile-sha256", help="separately approved local argument profile hash")
            cmd.add_argument("--out", type=Path, required=True)
        elif mode == "capture-shared-app":
            for name in ("app-request", "readback-profile", "out"):
                cmd.add_argument("--" + name, type=Path, required=True)
            cmd.add_argument("--app-run", required=True)
            cmd.add_argument("--app-timeout-seconds", type=app_timeout,
                             help=f"trusted local app only: per invocation, 1..{hostapp.MAX_TIMEOUT}s (default {hostapp.TIMEOUT}s)")
        if mode in ("shared-app-plan", "capture-shared-app"):
            cmd.add_argument("--trusted-app", type=Path, help="explicitly trusted standalone lab Python CLI")
            cmd.add_argument("--station-app", type=Path, help="explicit trusted station-only Python CLI")
            cmd.add_argument("--audit-app", type=Path, help="explicit trusted audit-only Python CLI")
            cmd.add_argument("--invocation-profile", type=Path, help="explicit local role-specific argument profile")
            cmd.add_argument("--station-state", type=Path, required=mode == "capture-shared-app")
            cmd.add_argument("--audit-state", type=Path, required=mode == "capture-shared-app")
        else:
            for name in ("app_request", "station", "audit"):
                cmd.add_argument("--" + name.replace("_","-"), type=Path, required=True)
            for name in ("app_run", "station_receipt", "audit_receipt"):
                cmd.add_argument("--" + name.replace("_","-"), required=True)
    cmd = sub.add_parser("inspect-shared-app", allow_abbrev=False,
                         help="show closed-state schema hints and optionally verify approved broker evidence")
    for name in ("station-state", "audit-state", "record", "trial"):
        cmd.add_argument("--" + name, type=Path)
    cmd.add_argument("--plan", choices=shared.PLANS)
    for name in ("receipt", "run", "result"):
        cmd.add_argument("--" + name, help="independently saved broker SHA256")
    cmd.add_argument("--json", action="store_true")
    cmd = sub.add_parser("rehearse-shared-app", help="prepare or run an explicitly approved local app rehearsal",
                         allow_abbrev=False)
    for name in ("record", "trial", "job", "session", "station-state", "audit-state"):
        cmd.add_argument("--" + name, type=Path, required=True)
    for name in ("trusted-app", "station-app", "audit-app"):
        cmd.add_argument("--" + name, type=Path)
    cmd.add_argument("--plan", choices=shared.PLANS, required=True)
    for name in ("receipt", "run", "result"):
        cmd.add_argument("--" + name, required=True)
    approval = cmd.add_mutually_exclusive_group(required=True)
    approval.add_argument("--prepare", action="store_true", help="reviewable plan only; never launches an app")
    approval.add_argument("--approve-app-run", help="exact locally reviewed app run SHA256 from preparation")
    cmd.add_argument("--app-timeout-seconds", type=app_timeout,
                     help=f"approved execution only: per invocation, 1..{hostapp.MAX_TIMEOUT}s (default {hostapp.TIMEOUT}s)")
    cmd.add_argument("--json", action="store_true")
    source = sub.add_parser("verify-source", help="recompute a publisher export offline")
    source.set_defaults(json=False)
    source.add_argument("--record", type=Path, required=True)
    source.add_argument("--receipt", required=True)
    prep = sub.add_parser("prepare", help="bind an external baseline and acknowledged MQTT stream to independent requirements")
    for field in ("requirements", "target", "baseline", "journal", "out"):
        prep.add_argument("--" + field, required=True, type=Path)
    prep.set_defaults(json=False)
    for name, help_text in (
        ("example", "check bundled raw QNX evidence with no guest or network"),
        ("verify", "check a captured rehearsal against independently retained pins"),
        ("rehearse", "run an isolated rehearsal from external exports or a synthetic fixture"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--plan", choices=("auto",) + PLANS, default="auto")
        evidence_json_options(cmd)
        if name == "example":
            cmd.add_argument("fixture", choices=tuple(EXAMPLES), nargs="?", default="line")
            continue
        cmd.add_argument("--contract", type=Path, required=True)
        cmd.add_argument("--pin", required=True, help="expected SHA256 of desired-state contract")
        if name == "verify":
            cmd.add_argument("--record", type=Path, required=True)
            cmd.add_argument("--receipt", required=True, help="expected SHA256 emitted at capture")
        else:
            cmd.add_argument("--writer", type=Path, help="synthetic publisher input only")
            cmd.add_argument("--baseline", type=Path, help="logical retained-state export")
            cmd.add_argument("--journal", type=Path, help="ordered application PUBLISH/PUBACK export")
            cmd.add_argument("--inventory", type=Path)
            cmd.add_argument("--guest", type=Path, required=True, help="pinned compatible disposable QNX image")
            cmd.add_argument("--out", type=Path, required=True, help="must not exist")
    return parser.parse_args(argv)


def report(args, contract, rows, selected):
    status = 0 if selected else 2
    external = contract["schema"] == imported.SCHEMA
    result = dict(status=status, mode=args.mode, gateway=contract["gateway"], release=contract["release"],
                  contract=args.pin, receipt=args.receipt, destination=contract["destination"],
                  required_revision=contract["tip"], requested=args.plan, qualified=selected,
                  observations=rows, input_kind="imported" if external else "fixture",
                  recorded_example=args.mode == "example", deployment=False, guest_exchange_seconds=2)
    fresh = args.mode in ("rehearse", "gate")
    if args.json:
        if getattr(args, "timing_json", False):
            result["guest_timing"] = dict(
                schema="qnx-guest-timing/1",
                source="current-guest-run" if fresh else "recorded-guest-run",
                guest_started_this_invocation=fresh,
                scope="retained-absence-probe",
                configured_window_seconds=result["guest_exchange_seconds"],
            )
        print(json.dumps(result, sort_keys=True))
        return status
    print("FRESH QNX REHEARSAL + READBACK" if fresh else
          "RECORDED QNX REHEARSAL | recomputed offline")
    print("%s / %s | revision %d | destination %s only" %
          (contract["gateway"], contract["release"], contract["tip"], contract["destination"]))
    if "returning" in rows.get(args.plan, {}):
        client = rows[args.plan]["returning"]
        print("Retained state plus one offline client: %s | %s must deliver %s first and stay there." %
              (client["client_id"], client["topic"], json.dumps(client["expected_first"])))
        probe = rows[args.plan].get("backup_probe")
        if probe:
            print("Disposable backup probe: retained baseline matched; queued before replay:",
                  json.dumps(probe["queued"]))
        else:
            print("Empty lab queue at enrollment. Existing backlog not tested.")
        print("Isolated subscriber only. No deployment.")
    elif external:
        print("Imported logical snapshot and %d acknowledged changes. No deployment or client reconnection." %
              (contract["tip"] - contract["base"]))
    if not external or contract["destination"] == "1.5.5":
        print("Historical test broker only. Never deploy this version.")
    for name, row in rows.items():
        details = "; ".join(v if k == "@returning" else k + ": " + v
                            for k, v in row["errors"].items())
        if "returning" in row:
            client = row["returning"]
            deliveries = " then ".join(json.dumps(v) for v in client["delivered"]) or "no message"
            print("  %-18s retained %d/%d | %s | %s | %s" %
                  (name, row["met"], row["total"], "resumed" if client["session_present"] else "session lost",
                   deliveries, details or "requirements met"))
        else:
            print("  %-18s %d/%d  %s" % (name, row["met"], row["total"], details or "requirements met"))
    window = ("this guest run" if fresh else
              "the recorded guest run (no guest started for this check)")
    print("Retained absence: acknowledged subscription plus a retained control in a 2s exchange from "
          + window + ".")
    print("Gate receipt SHA256:" if args.mode in ("gate", "check-gate") else "Receipt SHA256:", args.receipt)
    if selected:
        print("QUALIFIED IN REHEARSAL:", selected, "(exit 0)")
    else:
        if args.plan == "auto":
            print("HOLD: no eligible plan met this contract (exit 2)")
        else:
            print("HOLD:", args.plan, "does not meet the contract (exit 2)")
        alternative = next((n for n in ("inventory", "backup", "empty-changes", "backup-journal",
                                       "session-journal", "session-latest")
                            if n in rows and not rows[n]["errors"]), None)
        if alternative:
            print("Separately qualified:", alternative, "| requested plan remains blocked.")
        elif "backup_probe" in rows.get(args.plan, {}):
            print("None of the tested plans met this client contract. Retained scores alone do not qualify a plan.")
    return status


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = arguments(argv)
        if getattr(args, "timing_json", False):
            args.json = True
        if args.mode == "rehearse-shared-app" and args.prepare and args.app_timeout_seconds is not None:
            raise UsageError("--app-timeout-seconds: execution only")
    except UsageError as exc:
        message = usage_hint(str(exc))
        if explicitly_requests_json(argv):
            return stop(True, message)
        print("STOP: invalid invocation (exit 3):", message, file=sys.stderr)
        return 3
    try:
        if args.mode == "check-host-preflight":
            from recovery import host_preflight
            return host_preflight.check(args)
        if args.mode == "inspect-shared-app":
            return inspection.run(args)
        if args.mode == "rehearse-shared-app":
            return guided.rehearse(args)
        if args.mode == "shared-app-plan":
            return shared_app.prepare(args)
        if args.mode == "capture-shared-app":
            return readback.capture(args)
        if args.mode == "check-shared-app":
            return shared_app.verify(args)
        if args.mode == "shared-plan":
            return shared.prepare(args)
        if args.mode == "run-shared":
            return shared.capture(args)
        if args.mode == "check-shared":
            return shared.verify(args)
        if args.mode == "handoff-plan":
            return handoff.prepare(args)
        if args.mode == "check-handoff":
            return handoff.verify(args)
        if args.mode == "app-plan":
            return effect.prepare(args)
        if args.mode == "check-app":
            return effect.verify(args)
        if args.mode in ("gate", "check-gate"):
            if args.mode == "gate":
                args.record = args.out
                args.receipt, lock = gate.run(args)
            desired, rows, selected, args.pin = gate.verify(args.record, args.receipt, args.plan)
            if args.mode == "gate" and not args.lock:
                print("Repeat lock for this exact input, plan and contract, not a verdict:", lock)
            return report(args, desired, rows, selected)
        if args.mode == "preflight":
            publisher.preflight(args)
            return 0
        if args.mode in ("publish", "observe"):
            publisher.capture(args)
            return 0
        if args.mode == "verify-source":
            publisher.verify(args.record, args.receipt)
            return 0
        if args.mode == "prepare":
            imported.prepare(args.requirements, args.target, args.baseline, args.journal, args.out)
            return 0
        if args.mode == "example":
            need(args.fixture in EXAMPLES, "no published capture for this fixture")
            args.pin, args.receipt = EXAMPLES[args.fixture]
            imported_example = args.fixture.startswith("packing")
            section = "import" if imported_example else "recovery"
            suffix = ".contract.json" if imported_example else ".policy.json"
            args.contract = ROOT / "examples" / section / (args.fixture + suffix)
            args.record = ROOT / "evidence" / section / args.fixture
            if args.fixture in ("desk", "receipt"):
                export = ROOT / "evidence" / "publisher" / args.fixture
                source_pin = RECEIPT_SOURCE if args.fixture == "receipt" else DESK_SOURCE
                publisher.verify(export, source_pin, quiet=True)
                args.contract = export / "contract.json"
                args.record = ROOT / "evidence" / "import" / args.fixture
                if not args.json:
                    print("Baseline and publisher acknowledgements rechecked against QNX source capture.")
                    if args.fixture == "receipt":
                        print("Local MQTT client | Mosquitto 2.1.4 source | four observed PUBACKs.")
        raw = read(args.contract, 65536)
        obj = parse(raw)
        external = type(obj) is dict and obj.get("schema") == imported.SCHEMA
        desired = imported.contract(raw, args.pin) if external else policy(raw, args.pin)
        if external and args.mode == "rehearse":
            need(args.journal and args.baseline and not args.writer and not args.inventory,
                 "provide only --baseline and --journal for an import contract")
            rows, selected, args.receipt = imported.capture(
                args.out, desired, args.pin, read(args.baseline, 65536), read(args.journal, 65536), args.guest, args.plan)
        elif external:
            rows, selected = imported.verify(args.record, desired, args.pin, args.receipt, args.plan)
        elif args.mode == "rehearse":
            need(args.writer and not args.baseline and not args.journal, "provide --writer for a fixture contract")
            rows, selected, args.receipt = capture(
                args.out, desired, args.pin, read(args.writer), read(args.inventory) if args.inventory else None,
                args.guest, args.plan)
        else:
            rows, selected = verify(args.record, desired, args.pin, args.receipt, args.plan)
        return report(args, desired, rows, selected)
    except subprocess.TimeoutExpired:
        return stop(args.json, "a bounded rehearsal process timed out; check the lab and start with fresh outputs")
    except KeyboardInterrupt:
        return stop(args.json, "interrupted by operator; no qualifying evidence")
    except (ValueError, OSError, KeyError, TypeError, OverflowError, IndexError, RecursionError,
            subprocess.SubprocessError) as exc:
        return stop(args.json, str(exc))


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
