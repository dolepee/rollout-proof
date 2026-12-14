"""Check pinned stock-host effects, never execute an engine or approve deployment."""
import hashlib
import json
import os
import re
import stat

APPROVAL = "rollout-host-checkpoint-approval/1"
OBSERVATION = "rollout-host-checkpoint-observation/1"
PROFILE = "ekuiper-file-latest-route/1"
LEGACY_MAP = "legacy-gob-map"
ENVELOPE = "gob-checkpoint-envelope"
REFUSAL = "gob: decoding into local type *map[string]interface {}, received remote type checkpointEnvelope"
STATE_FILES = "checkpoint.db connections/connection.yaml extState.db sqliteKV.db trace.db"
MAX_DOCUMENT = 65536
HASH = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def is_pin(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "duplicate input field")
        out[key] = value
    return out


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique)


def pinned(raw, expected):
    require(is_pin(expected) and 0 < len(raw) <= MAX_DOCUMENT and sha(raw) == expected,
            "input differs from its separately saved pin or size bound")
    obj = parse(raw)
    require(canonical(obj) == raw, "input is not canonical JSON")
    return obj


def exact(obj, fields):
    require(type(obj) is dict and set(obj) == set(fields.split()), "missing or unknown input field")


def scalar(value):
    return type(value) is str and TOKEN.fullmatch(value) is not None


def sequence_number(value):
    return type(value) is int and 0 <= value < 2**53


def release(value, version):
    exact(value, "product version archive_sha256 executable_sha256")
    require(value["product"] == "eKuiper" and value["version"] == version
            and is_pin(value["archive_sha256"]) and is_pin(value["executable_sha256"]),
            "unsupported eKuiper release or missing exact build pin")


def state_files(obj):
    exact(obj, STATE_FILES)
    require(all(is_pin(v) for v in obj.values()), "incomplete stopped state file pins")


def saved_checkpoint(obj):
    exact(obj, "files latest_row_sha256 latest_key encoding capture_approval_sha256 capture_observation_sha256")
    state_files(obj["files"])
    require(all(is_pin(obj[k]) for k in ("latest_row_sha256", "capture_approval_sha256",
                                        "capture_observation_sha256")) and sequence_number(obj["latest_key"])
            and obj["encoding"] in (LEGACY_MAP, ENVELOPE),
            "missing independent closed checkpoint row evidence")


def rules(obj):
    exact(obj, "stream_sha256 rule_sha256")
    require(all(is_pin(v) for v in obj.values()), "pin the exact saved rule and stream metadata")


def probe_rows(raw, expected):
    require(0 < len(raw) <= MAX_DOCUMENT and sha(raw) == expected, "wrong independently approved probe bytes")
    rows = parse(raw)
    require(type(rows) is list and 1 <= len(rows) <= 16, "invalid number of read-only probe rows")
    for row in rows:
        exact(row, "seq kind route")
        require(sequence_number(row["seq"]) and row["kind"] == "probe" and row["route"] == "no-update",
                "probe must not set or repair the route")
    require(all(a["seq"] < b["seq"] for a, b in zip(rows, rows[1:])),
            "approved probe sequence must be in strictly increasing order")
    return rows


def contract(spec, probe_input):
    exact(spec, "schema profile capture_policy_sha256 rollback_build writer_build configuration_sha256 probe_sha256 rule_metadata checkpoints expected_saved_active")
    require(spec["schema"] == APPROVAL and spec["profile"] == PROFILE, "unsupported host rehearsal profile")
    require(all(is_pin(spec[x]) for x in ("capture_policy_sha256", "configuration_sha256", "probe_sha256")),
            "need independent approval, effective runtime config and probe pins")
    release(spec["rollback_build"], "2.4.5")
    release(spec["writer_build"], "2.5.0-alpha.5")
    require(spec["rollback_build"]["executable_sha256"] != spec["writer_build"]["executable_sha256"],
            "old and rewriting builds must be distinct")
    rules(spec["rule_metadata"])
    copies = spec["checkpoints"]
    exact(copies, "reference rewritten")
    for record in copies.values():
        saved_checkpoint(record)
    require(copies["reference"]["files"]["checkpoint.db"] != copies["rewritten"]["files"]["checkpoint.db"]
            and copies["reference"]["encoding"] == LEGACY_MAP and copies["rewritten"]["encoding"] == ENVELOPE,
            "need separate exact legacy and rewritten checkpoint row formats")
    for key in ("capture_approval_sha256", "capture_observation_sha256"):
        require(copies["reference"][key] != copies["rewritten"][key],
                "distinct original prelaunch and observation receipts required for both backups")
    want = spec["expected_saved_active"]
    require(scalar(want), "expected saved route must be independently declared")
    return [dict(row, active=want) for row in probe_rows(probe_input, spec["probe_sha256"])]


def observe(doc, spec, case):
    exact(doc, "schema profile capture_policy_sha256 rollback_build configuration_sha256 probe_sha256 saved_checkpoint preserved_files rule_metadata closed normally_started decode_error probe_outputs")
    require(doc["schema"] == OBSERVATION and doc["profile"] == PROFILE
            and doc["capture_policy_sha256"] == spec["capture_policy_sha256"],
            "observation belongs to a different original capture policy or profile")
    require(doc["rollback_build"] == spec["rollback_build"] and
            (doc["configuration_sha256"], doc["probe_sha256"]) ==
            (spec["configuration_sha256"], spec["probe_sha256"]),
            "observed old build, effective prelaunch configuration or probe differs from the approval")
    chosen = spec["checkpoints"][case]
    saved_checkpoint(doc["saved_checkpoint"])
    state_files(doc["preserved_files"])
    require(doc["saved_checkpoint"] == chosen and doc["preserved_files"] == chosen["files"],
            "observation belongs to a different or changed stopped checkpoint")
    rules(doc["rule_metadata"])
    require(doc["rule_metadata"] == spec["rule_metadata"], "persisted rule or stream differs from the approval")
    require(doc["closed"] is True and doc["normally_started"] is True, "bounded probe observation is incomplete")
    rows = doc["probe_outputs"]
    require(type(rows) is list and len(rows) <= 32, "probe outputs exceed the capture shape")
    for row in rows:
        exact(row, "seq kind route active")
        require(sequence_number(row["seq"]) and row["kind"] == "probe" and row["route"] == "no-update"
                and scalar(row["active"]), "unsupported eKuiper file sink row")
    type_error = doc["decode_error"]
    if type_error is None:
        require(bool(rows), "no observed probe output; silence is not a compatibility result")
    else:
        require(type_error == REFUSAL and chosen["encoding"] == ENVELOPE and not rows,
                "unconfirmed or contradictory checkpoint decoder refusal")
    return dict(encoding=chosen["encoding"], checkpoint_sha256=chosen["files"]["checkpoint.db"],
                capture_approval_sha256=chosen["capture_approval_sha256"],
                capture_observation_sha256=chosen["capture_observation_sha256"],
                decode_error=type_error, rows=rows)


def decision(spec, approval_pin, baseline, trial, case, probe_input):
    expected = contract(spec, probe_input)
    require(case in ("reference", "rewritten"), "requested backup is not independently approved")
    before = observe(baseline, spec, "reference")
    require(before["decode_error"] is None and before["rows"] == expected,
            "control did not reproduce the independently approved reopened state and probe order")
    after = observe(trial, spec, case)
    if after["decode_error"] == REFUSAL:
        failures = ["old build refused the recorded rewritten checkpoint encoding"]
    elif after["rows"] != expected:
        failures = ["observed probe order or reopened saved setting differs"]
    else:
        failures = []
    return dict(decision="BLOCK" if failures else "PROCEED_TO_REHEARSAL", status=2 if failures else 0,
                approval_sha256=approval_pin, capture_policy_sha256=spec["capture_policy_sha256"],
                requested=case, profile=PROFILE, rollback_build=spec["rollback_build"],
                writer_build=spec["writer_build"], configuration_sha256=spec["configuration_sha256"],
                probe_sha256=spec["probe_sha256"], baseline=before, observed=after, expected=expected, reasons=failures,
                deployment=False, qnx_verified=False)


def bounded(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        start = os.fstat(f.fileno())
        require(stat.S_ISREG(start.st_mode) and 0 < start.st_size <= MAX_DOCUMENT,
                "expected a bounded regular record file")
        raw = f.read(MAX_DOCUMENT + 1)
        end = os.fstat(f.fileno())
        require((end.st_size, end.st_mtime_ns, end.st_ctime_ns) ==
                (len(raw), start.st_mtime_ns, start.st_ctime_ns) and len(raw) == start.st_size,
                "record changed while reading")
    return raw


def check(args):
    try:
        spec = pinned(bounded(args.approval), args.approval_pin)
        probe_input = bounded(args.probe)
        contract(spec, probe_input)
        baseline = pinned(bounded(args.reference), args.reference_pin)
        trial = pinned(bounded(args.observation), args.observation_pin)
        out = decision(spec, args.approval_pin, baseline, trial, args.case, probe_input)
        out.update(reference_receipt_sha256=args.reference_pin, observation_receipt_sha256=args.observation_pin)
    except (TypeError, ValueError, OSError, OverflowError, UnicodeError, RecursionError) as exc:
        reason = "required evidence not available as bounded regular files" if isinstance(exc, OSError) else str(exc)
        out = dict(decision="UNKNOWN", status=3, reason=reason, deployment=False, qnx_verified=False)
    if args.json:
        print(json.dumps(out, sort_keys=True))
    else:
        print("HOST PREFLIGHT | synthetic Linux app evidence only; not a QNX or deployment qualification")
        print(out["decision"], "(exit %d)" % out["status"])
        if "reason" in out:
            print(out["reason"])
        else:
            print("Requested stopped checkpoint SHA256:", out["observed"]["checkpoint_sha256"])
            print("Stock release:", out["rollback_build"]["version"],
                  "| prelaunch configuration SHA256:", out["configuration_sha256"])
            print("Observed ordered probe rows:", len(out["observed"]["rows"]),
                  "| independently required:", len(out["expected"]))
            for why in out["reasons"]:
                print(why)
            if out["status"] == 0:
                print("Matching host state may proceed to independent QNX rehearsal; it does not approve rollback.")
    return out["status"]
