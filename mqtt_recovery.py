"""Check the native sequence, checkpoint identity, and recovered MQTT payloads."""

import json
import re


def fields(line):
    return dict(item.split("=", 1) for item in line.split())


def verify_recovery(path, adapter_hash_path, provenance):
    lines = path.read_text().splitlines()

    def marked(prefix):
        return [line[len(prefix):] for line in lines if line.startswith(prefix)]

    def one(prefix):
        rows = marked(prefix)
        if len(rows) != 1:
            raise ValueError(f"Expected exactly one {prefix}")
        return rows[0]

    target = one("MQTT_RECOVERY_TARGET=")
    if not target.startswith("QNX 8.0") or one("MQTT_RECOVERY_QNX_STATUS=") != "0":
        raise ValueError("The recovery gate did not finish successfully on QNX 8.0")

    expected_binaries = {"rollout-proof": provenance["checker_sha256"]}
    expected_binaries.update((f"mosquitto-v{index}", digest)
                             for index, digest in enumerate(provenance["broker_sha256"], 1))
    for name, digest in expected_binaries.items():
        if one(f"MQTT_RECOVERY_BINARY_{name}=") != digest:
            raise ValueError(f"Unexpected guest hash for {name}")
    adapter_digest, adapter_name = adapter_hash_path.read_text().split()
    if (adapter_name != "rollout-mqtt-recovery" or not re.fullmatch(r"[0-9a-f]{64}", adapter_digest) or
        one(f"MQTT_RECOVERY_BINARY_{adapter_name}=") != adapter_digest):
        raise ValueError("The guest recovery adapter did not match the compiled binary")

    events = [json.loads(line) for line in lines if line.startswith("{")]
    decisions = [event for event in events if event["event"] == "decision"]
    order = "handoff,checkpoint,attempt-rollback,recover"
    expected_decision = {
        "workload": "mqtt-recovery", "direction": "upgrade", "scope": "tested_order",
        "policy": "eligible", "verdict": "verified", "plan": order, "verified": 1,
    }
    if len(decisions) != 1 or any(decisions[0].get(key) != value for key, value in expected_decision.items()):
        raise ValueError("The unchanged checker did not approve the exact recovery rehearsal")

    steps = [event for event in events if event["event"] == "step"]
    if [step["component"] for step in steps] != ["baseline", *order.split(",")]:
        raise ValueError("The recovery sequence is incomplete or out of order")
    for index, step in enumerate(steps):
        observed = step["observed"]
        if (step["step"], step["order"], step["verdict"], observed["phase_ok"]) != (index, order, "verified", 1):
            raise ValueError(f"Unexpected gate observation at step {index}")
        if (observed["publishes_before"], observed["publishes_after"]) != (1, int(index >= 2)):
            raise ValueError(f"Unexpected retained publication count at step {index}")
    before, upgraded, checkpoint, rejected, recovered = (event["observed"] for event in steps)
    if (before["broker_version"], before["retained_before_match"],
        upgraded["broker_version"], upgraded["retained_before_match"],
        checkpoint["broker_ready"], checkpoint["saved_db_format"],
        checkpoint["retained_before_match"], checkpoint["retained_after_match"]) != (1, 1, 2, 1, 0, 4, 1, 1):
        raise ValueError("The pre-upgrade payload and the v2 checkpoint were not both verified")
    if (rejected["broker_version"], rejected["broker_exit"], rejected["unsupported_database"],
        rejected["subscriber_could_connect"], rejected["same_checkpoint"]) != (1, 1, 1, 0, 1):
        raise ValueError("The old broker's rejection was not verified")
    if "Unsupported persistent database format" not in one("MQTT_RECOVERY_V1_ERROR "):
        raise ValueError("The old broker did not report a format rejection")
    if (recovered["broker_version"], recovered["broker_ready"], recovered["same_checkpoint"],
        recovered["retained_before_match"], recovered["retained_after_match"]) != (2, 1, 1, 1, 1):
        raise ValueError("The new broker did not recover both retained messages from the original checkpoint")

    snapshots = [fields(row) for row in marked("MQTT_RECOVERY_DATABASE ")]
    phases = ["before_v1_attempt", "after_v1_rejection", "before_v2_restart", "after_v2_restart"]
    if [row["phase"] for row in snapshots] != phases:
        raise ValueError("Expected all four checkpoint observations in order")
    fingerprints = {(row["path"], row["device"], row["inode"], row["sha256"], row["format"]) for row in snapshots}
    if len(fingerprints) != 1:
        raise ValueError("The database identity or contents changed between checkpoints")
    _, _, _, digest, version = fingerprints.pop()
    if version != "4" or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("The persistent checkpoint did not have a valid format or checksum")

    expected_payloads = {
        "rollout-proof/before": "retained-before-v2",
        "rollout-proof/after": "accepted-by-v2-after-upgrade",
    }
    publishes = [fields(row) for row in marked("MQTT_RECOVERY_PUBACK ")]
    if [(row["broker"], row["topic"], row["payload"]) for row in publishes] != [
        (f"v{index}", topic, payload) for index, (topic, payload) in enumerate(expected_payloads.items(), 1)
    ]:
        raise ValueError("Expected one acknowledged publish on v1 and one on v2 before recovery")
    observations = [fields(row) for row in marked("MQTT_RECOVERY_RETAINED ")]
    subscribers = [row for row in observations if row["phase"] == "roll-forward"]
    if (len(subscribers) != 2 or len({row["pid"] for row in subscribers}) != 2 or
        any(row["broker"] != "v2" for row in subscribers) or
        {row["topic"]: row["payload"] for row in subscribers} != expected_payloads):
        raise ValueError("Two independent subscribers did not recover the exact retained payloads")

    return {"target": target, "checkpoint": snapshots[0], "subscribers": subscribers,
            "rollback_exit": rejected["broker_exit"], "capture": "\n".join(lines)}
