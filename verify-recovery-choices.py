#!/usr/bin/env python3
"""Check two independent recorded QNX rehearsals. No SDK, network or disk output."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import runpy
import sys
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parent
E = ROOT / "evidence"
SUITE = "qnx-8.0.0-clean-checkout.txt"
RECOVERY = "qnx-8.0.0-mqtt-recovery.txt"
ADAPTER = "qnx-8.0.0-mqtt-recovery.adapter.sha256"
COMPARISON = "mosquitto-backup-comparison.txt"
DIGESTS = {
    SUITE: "0412a939bf059c3576f1d29b6484de05d59d3512074ee60f688988123bf1f9dd",
    RECOVERY: "ab214aab84ef1eb26c7ca52fcae52a405e4aa2377afd573578ad935b732af800",
    ADAPTER: "ab24eec0e3f7948c318bbeb0b5830460b9986e1d372b30452aea3891cafdb1f3",
    COMPARISON: "d14535e0be328b6d40168c5ec1f7747d5fa249aa97441aa8104d333a7b09a274",
}
ZIP_SHA256 = "80b23990da923f526407a6a3d574506fc03aff235637cf96030d6cfcdd0e6f32"
SUITE_SOURCE = "1d21f403c345d2685f3175c2a8f55a128d0a7734"
RELEASE = "046ba62280435204897541121c04d7fc00226837"
BEFORE = ("rollout-proof/before", "retained-before-v2")
AFTER = ("rollout-proof/after", "accepted-by-v2-after-upgrade")


def require(condition, why):
    if not condition:
        raise ValueError(why)


def pin(data, expected, name):
    require(sha256(data).hexdigest() == expected, f"{name}: SHA-256 mismatch")


def fields(text):
    pairs = [p.split("=", 1) for p in text.split()]
    require(all(len(p) == 2 and all(p) for p in pairs), "malformed observation")
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate observation key")
    return out


def comparison(text, provenance):
    lines = text.splitlines()

    def rows(prefix):
        return [ln[len(prefix):] for ln in lines if ln.startswith(prefix)]

    require(rows("RESTORE_COMPARE_TARGET=") == ["QNX 8.0.0 x86pc"] and
            rows("RESTORE_COMPARE_STATUS=") == ["0"], "incomplete QNX comparison")
    for n, digest in enumerate(provenance["broker_sha256"], 1):
        require(rows(f"RESTORE_COMPARE_BINARY_mosquitto-v{n}=") == [digest],
                f"comparison broker {n} differs from the verified suite")

    expected_phases = ["format3_snapshot", "before_v1_attempt", "compare_downgrade",
                       "before_v2_restart", "compare_roll_forward", "restored_format3_snapshot"]
    snapshots = [fields(x) for x in rows("MQTT_RECOVERY_DATABASE ")]
    require([x["phase"] for x in snapshots] == expected_phases, "unexpected sequence of checkpoints")
    require(len({x["path"] for x in snapshots}) == 1 and all(re.fullmatch("[0-9a-f]{64}", x["sha256"])
            for x in snapshots), "invalid checkpoint path or digest")
    def identity(x):
        return tuple(x[k] for k in ("device", "inode", "sha256", "format", "path"))
    require(snapshots[0]["format"] == "3" and identity(snapshots[0]) == identity(snapshots[-1]),
            "restored backup does not match format-3 snapshot")
    require(snapshots[1]["format"] == "4" and len({identity(x) for x in snapshots[1:-1]}) == 1
            and snapshots[0]["sha256"] != snapshots[1]["sha256"], "format-4 checkpoint identity changed")
    errors = rows("MQTT_RECOVERY_V1_ERROR ")
    require(len(errors) == 1 and "Unsupported persistent database format version 4 (need version 3)"
            in errors[0], "old broker format refusal missing")

    bodies = [fields(x) for x in rows("MQTT_RECOVERY_RETAINED ")]
    expected = [("backup-control","v1",*BEFORE), ("upgraded-control","v2",*BEFORE),
                ("checkpoint","v2",*BEFORE), ("checkpoint","v2",*AFTER),
                ("compare-roll-forward","v2",*BEFORE), ("compare-roll-forward","v2",*AFTER),
                ("compare-restored-v1","v1",*BEFORE)]
    require([(x["phase"],x["broker"],x["topic"],x["payload"]) for x in bodies] == expected,
            "payload, broker, phase or number of retained observations disagrees")
    require(all(x["pid"].isdigit() for x in bodies) and bodies[4]["pid"] != bodies[5]["pid"],
            "restart observations are not distinct subscribers")
    missing = [fields(x) for x in rows("RESTORE_COMPARE_MISSING ")]
    require(missing == [{"topic": AFTER[0], "suback": "1", "bounded_receive_timeout": "1"}],
            "backup absence was not checked by an acknowledged subscription with a bounded wait")
    table = []
    for x in map(fields, rows("RESTORE_COMPARE ")):
        table.append((x["branch"], x["ready"], x["retained_before"], x["retained_after"]))
    require(table == [("in_place_downgrade","0","0","0"),("roll_forward","1","1","1"),
                      ("restore_v1_backup","1","1","0")], "branch summaries contradict probe observations")
    return {branch: (ready == "1", int(before) + int(after)) for branch,ready,before,after in table}


def verify(archive=None):
    # Cross-check original bytes before accepting parsed evidence.
    for name, digest in DIGESTS.items():
        pin((E / name).read_bytes(), digest, name)
    raw = (E / COMPARISON).read_bytes()
    if archive:
        pin(archive.read_bytes(), ZIP_SHA256, archive.name)
        with ZipFile(archive) as z:
            require(z.namelist().count("recorded-comparison.txt") == 1 and
                    z.read("recorded-comparison.txt") == raw, "codelab member differs")
    lib = runpy.run_path(str(ROOT / "verify-report.py"))
    reports = lib["read_report"](E / SUITE, require_mqtt=True, require_provenance=True)
    lib["verify"](reports)
    meta = reports["PLAN", "mqtt"]["provenance"]
    require(meta["source_commit"] == SUITE_SOURCE, "unexpected native suite source commit")
    from mqtt_recovery import verify_recovery
    verify_recovery(E / RECOVERY, E / ADAPTER, meta)
    return comparison(raw.decode("utf-8"), meta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codelab-zip", type=Path, help="also authenticate the original, separately downloaded public ZIP")
    arg = parser.parse_args()
    try:
        results = verify(arg.codelab_zip)
    except (OSError, ValueError, KeyError, BadZipFile) as e:
        parser.exit(1, f"FAIL: {e}\n")
    print("Verified recorded evidence, NOT a new QNX boot.")
    print(f"Base native suite: {SUITE_SOURCE}; comparison packaged for: {RELEASE}")
    print("Action                       Broker ready   Retained payloads")
    for name, label in [("in_place_downgrade","Downgrade in place"), ("restore_v1_backup","Restore pre-upgrade backup"),
                        ("roll_forward","Restart newer broker")]:
        ready, n = results[name]
        print(f"{label:29}{'yes' if ready else 'no':15}{n}/2")
    print("Restore's second subscription was acknowledged; no retained payload arrived during the one-second observation.")
    print("For this checkpoint and these brokers, only restart recovered both acknowledged messages.")
    if arg.codelab_zip:
        print("Original release ZIP and recorded-comparison.txt matched.")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
