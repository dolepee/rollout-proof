"""Inputs are synthetic and small. The comparison is pinned to two historical binaries."""
import hashlib
import json
import re

OLD, NEW = "1.5.5", "1.5.6"
BINARIES = {
    OLD: "1b964697a61818ccee919347abdbc13e98a68f6adcd3f8a90291198dda690473",
    NEW: "083027ba47eb1eed9080d760b026c7b34aaf331479940d22be056d03dd6c7f5e",
}
PLANS = ("backup", "empty-changes", "backup-positive", "backup-journal", "inventory")


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def distinct(pairs):
    result = {}
    for key, val in pairs:
        need(key not in result, "duplicate JSON field")
        result[key] = val
    return result


def parse(raw):
    return json.loads(raw, object_pairs_hook=distinct)


def exact(obj, fields):
    need(type(obj) is dict and set(obj) == set(fields.split()), "unrecognized or incomplete fields")


def read(path, limit=16384):
    need(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit,
         "missing or invalid input: " + path.name)
    return path.read_bytes()


def require_evidence_entries(directory, expected, context):
    """Explain a fixed directory contract without accepting any extra entries."""
    need(directory.is_dir() and not directory.is_symlink(),
         context + ": choose the expected clean evidence directory")
    seen = {entry.name for entry in directory.iterdir()}
    expected = set(expected)
    if seen == expected:
        return

    def summarize(names):
        return ", ".join(json.dumps(name[:64] + ("..." if len(name) > 64 else ""))
                         for name in sorted(names)[:3]) + (
                             " and %d more" % (len(names)-3) if len(names) > 3 else "")

    issues = []
    if expected - seen:
        issues.append("missing " + summarize(expected - seen))
    if seen - expected:
        issues.append("unexpected " + summarize(seen - expected))
    raise ValueError(context + ": " + "; ".join(issues) +
                     ". Re-extract an untouched copy in a clean directory.")


def pin(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def ascii_value(value):
    return type(value) is str and re.fullmatch(r"[ -~]{1,24}", value)


def policy(raw, expected):
    need(pin(expected) and digest(raw) == expected, "contract does not match the precommitted digest")
    p = parse(raw)
    exact(p, "schema gateway release destination withdraw base tip writer_sha256 inventory_sha256 required witness")
    need(p["schema"] == "qnx-rollback/1", "unsupported contract")
    for name in ("gateway", "release"):
        need(isinstance(p[name], str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", p[name]),
             "invalid gateway or release")
    need(p["destination"] == OLD and p["withdraw"] == NEW,
         "unsupported destination or withdrawn version: historical fixture only")
    need(type(p["base"]) is int and type(p["tip"]) is int and 0 <= p["base"] < p["tip"] < 2**53
         and p["tip"] - p["base"] <= 16, "invalid revision interval")
    need(pin(p["writer_sha256"]) and (p["inventory_sha256"] is None or pin(p["inventory_sha256"])),
         "invalid input digest")
    need(type(p["required"]) is dict and 2 <= len(p["required"]) <= 8, "invalid topic scope")
    for name, value in p["required"].items():
        need(re.fullmatch("[a-zA-Z0-9_./-]{1,22}", name), "unsupported exact topic")
        need(value is None or pin(value), "expected a SHA256 value or explicit absence")
    need(isinstance(p["witness"], str) and p["required"].get(p["witness"]),
         "a positive liveness control is required")
    return p


def inputs(p, writer_raw, inventory_raw=None):
    need(digest(writer_raw) == p["writer_sha256"], "wrong application input")
    w = parse(writer_raw)
    exact(w, "gateway release base seed changes")
    need(type(w["base"]) is int and all(w[k] == p[k] for k in ("gateway", "release", "base")),
         "wrong gateway, release or backup revision")
    required, seed, changes = p["required"], w["seed"], w["changes"]
    need(type(seed) is dict and set(seed) <= set(required) and p["witness"] in seed
         and all(ascii_value(v) for v in seed.values()), "initial retained state is invalid")
    need(type(changes) is list and len(changes) == p["tip"] - p["base"], "missing changes")
    seen = {}
    for seq, event in enumerate(changes, p["base"] + 1):
        exact(event, "seq op topic value")
        need(type(event["seq"]) is int and event["seq"] == seq, "stale or unordered change")
        topic = event["topic"]
        need(isinstance(topic, str) and topic in required, "change is outside policy")
        if event["op"] == "delete":
            need(event["value"] is None, "deletion must be explicit")
        else:
            need(event["op"] == "put" and ascii_value(event["value"]), "invalid put")
        seen[topic] = event["op"]
    for t, val in required.items():
        if val is None:
            need(seen.get(t) == "delete", "absence requires an explicit deletion event")
    need(seen.get(p["witness"]) == "put", "liveness control must be in the seed and updates")
    # The fixture client cannot losslessly transmit a CR followed by NUL.
    for topic, value in list(seed.items()) + [(e["topic"], e["value"]) for e in changes if e["op"] == "put"]:
        need(len(topic) + len(value) != 11, "unsupported loopback response length")
    inv = None
    if p["inventory_sha256"] is not None:
        need(inventory_raw is not None and digest(inventory_raw) == p["inventory_sha256"],
             "missing or stale current inventory")
        inventory = parse(inventory_raw)
        exact(inventory, "gateway release tip values")
        need(type(inventory["tip"]) is int and all(inventory[k] == p[k] for k in ("gateway", "release", "tip")),
             "inventory belongs to a different release")
        inv = inventory["values"]
        need(type(inv) is dict and set(inv) == {t for t, val in required.items() if val is not None},
             "inventory does not cover every present topic")
        need(all(ascii_value(v) and digest(v.encode()) == required[t] for t, v in inv.items()),
             "inventory does not match the operator contract")
    else:
        need(inventory_raw is None, "unrequested inventory")
    return w, inv


def judge(p, actual):
    need(set(actual) == set(p["required"]), "incomplete observations")
    errors = {}
    for topic, wanted in p["required"].items():
        got = actual[topic]
        if wanted is None and got is not None:
            errors[topic] = "deleted value returned"
        elif wanted is not None and got is None:
            errors[topic] = "missing"
        elif got is not None and digest(got.encode()) != wanted:
            errors[topic] = "wrong value"
    return {"met": len(actual) - len(errors), "total": len(actual), "errors": errors}


def choose(rows, requested):
    if requested == "auto":
        # An independently supplied, complete inventory is simpler than backup + journal.
        order = ("inventory", "backup", "empty-changes", "backup-journal")
    else:
        need(requested in rows, "requested plan has no evidence")
        order = (requested,)
    for name in order:
        if name in rows and not rows[name]["errors"]:
            return name
    return None
