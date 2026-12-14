#!/usr/bin/env python3
"""Check native observations and decisions from the packaged QNX rehearsal."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import re

BASE_REHEARSALS = {("PLAN", "parcel"), ("PLAN", "spooler"), ("REPLAY", "spooler")}
EXPANDED_REHEARSALS = BASE_REHEARSALS | {
    ("REPLAY", "live"), ("REPLAY", "live-broken"), ("PLAN", "pipeline"), ("PLAN", "pipeline-unsafe")
}
REVIEWED_REHEARSALS = EXPANDED_REHEARSALS | {("PLAN", "watchdog")}
MQTT_REHEARSALS = REVIEWED_REHEARSALS | {("PLAN", "mqtt")}
MQTT_DIRECTIONS = ("upgrade", "rollback")
MQTT_GATE_MARKER = "ROLLOUT_MQTT_GATE_"
PIPELINE_COMPONENTS = ("reader", "indexer", "writer", "restore", "archive", "ingest", "export", "audit")
WORKLOADS = Path(__file__).resolve().with_name("workloads")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def manifest_bytes(workload):
    if workload == "pipeline-unsafe":
        pipeline = (WORKLOADS / "pipeline.conf").read_bytes()
        return (pipeline.replace(b"name pipeline\n", b"name pipeline-unsafe\n", 1) +
                b"\n# Negative control: the old restore worker rejects archives written by v2.\n"
                b"commute upgrade restore archive\n")
    return (WORKLOADS / f"{workload}.conf").read_bytes()


def manifest_directives(workload):
    for line in manifest_bytes(workload).decode().splitlines():
        words = line.split()
        if words and not words[0].startswith("#"):
            yield words


def verify_provenance(provenance, reports):
    require(provenance["schema"] in (2, 3) and
            re.fullmatch(r"[0-9a-f]{40}", provenance["source_commit"]) and
            re.fullmatch(r"[0-9a-f]{64}", provenance["checker_sha256"]),
            "Invalid source or checker identity")
    manifests = provenance["manifests_sha256"]
    require({name for _, name in reports} <= manifests.keys(), "Missing workload identities")
    for workload in {name for _, name in reports}:
        require(manifests[workload] == sha256(manifest_bytes(workload)).hexdigest(),
                f"Manifest digest disagrees with the checkout for {workload}")


def read_report(path, require_expanded=False, require_reviewed=False, require_provenance=False, require_mqtt=False):
    current = None
    reports = {}
    final = False
    provenance = None
    checker_digest = None
    mqtt_gates = {}
    for line in path.read_text().splitlines():
        if line.startswith("ROLLOUT_PROVENANCE="):
            require(provenance is None and not reports and not final, "Unexpected provenance marker")
            provenance = json.loads(line.split("=", 1)[1])
            require(isinstance(provenance, dict), "Invalid provenance marker")
        elif line.startswith("ROLLOUT_CHECKER_SHA256="):
            require(provenance is not None and checker_digest is None and not reports and not final,
                    "Unexpected target checker digest")
            checker_digest = line.split("=", 1)[1]
        elif line.startswith(("ROLLOUT_PLAN_BEGIN=", "ROLLOUT_REPLAY_BEGIN=")):
            require(current is None and not final, "Unexpected start of a rehearsal")
            kind, name = line.split("=", 1)
            current = (kind.split("_")[1], name)
            require(current not in reports, f"Duplicate rehearsal {current}")
            reports[current] = {"events": []}
        elif line.startswith("{"):
            require(current is not None, "Observation outside a rehearsal")
            reports[current]["events"].append(json.loads(line))
        elif line.startswith(("ROLLOUT_PLAN_END=", "ROLLOUT_REPLAY_END=")):
            kind, outcome = line.split("=", 1)
            name, status = outcome.split(":", 1)
            require(current == (kind.split("_")[1], name), "Mismatched rehearsal end")
            reports[current]["status"] = int(status)
            current = None
        elif line.startswith(MQTT_GATE_MARKER):
            require(current is None and not final and "status" in reports.get(("PLAN", "mqtt"), {}),
                    "MQTT gate receipt outside the completed MQTT rehearsal")
            direction, outcome = line[len(MQTT_GATE_MARKER):].split("=", 1)
            require(direction in MQTT_DIRECTIONS and direction not in mqtt_gates,
                    f"Unexpected or duplicate MQTT gate receipt: {direction}")
            status, payload = outcome.split(":", 1)
            mqtt_gates[direction] = {"status": int(status), "decision": json.loads(payload)}
        elif line.startswith("ROLLOUT_QEMU_STATUS="):
            require(current is None and not final, "Unexpected final status marker")
            require(line == "ROLLOUT_QEMU_STATUS=0", "QNX guest reported a failed rehearsal")
            final = True
    require(final and current is None, "QNX guest did not finish the complete rehearsal")
    if require_mqtt or (provenance is not None and "broker_sha256" in provenance):
        require(set(reports) == MQTT_REHEARSALS, "QNX evidence is missing the required MQTT rehearsal or suite")
    allowed = [REVIEWED_REHEARSALS, MQTT_REHEARSALS]
    if not require_reviewed:
        allowed.append(EXPANDED_REHEARSALS)
        if not require_expanded:
            allowed.append(BASE_REHEARSALS)
    require(set(reports) in allowed, "QNX evidence is missing a required rehearsal")
    require(not require_provenance or provenance is not None, "Missing build provenance")
    if provenance is not None:
        verify_provenance(provenance, reports)
        require(checker_digest == provenance["checker_sha256"], "Target executable does not match the build identity")
        for report in reports.values():
            report["provenance"] = provenance
    if ("PLAN", "mqtt") in reports and (require_mqtt or mqtt_gates or
                                       (provenance is not None and provenance["schema"] == 3)):
        require(set(mqtt_gates) == set(MQTT_DIRECTIONS), "QNX evidence is missing an MQTT gate receipt")
        reports["PLAN", "mqtt"]["gates"] = mqtt_gates
    return reports


def one(report, event, **attributes):
    matches = [entry for entry in report["events"] if entry["event"] == event and
               all(entry.get(key) == value for key, value in attributes.items())]
    require(len(matches) == 1, f"Expected one {event} with {attributes}")
    return matches[0]


def step(report, direction, order, index, verdict, **observations):
    row = one(report, "step", direction=direction, order=order, step=index)
    require(row["verdict"] == verdict, f"Unexpected {direction} verdict at {order} step {index}")
    actual = row["observed"]
    for key, value in observations.items():
        require(actual.get(key) == value, f"Expected {key}={value} at {order} step {index}")
    return actual


def decision(report, direction, verdict, plan, verified, blocked, pruned=0):
    result = one(report, "decision", direction=direction)
    require((result["verdict"], result["plan"], result["verified"], result["blocked"],
             result["inconclusive"], result.get("pruned", 0))
            == (verdict, plan, verified, blocked, 0, pruned), f"Unexpected {direction} decision: {result}")


def verdict_from_steps(steps, order, requirements):
    components = ["baseline", *order.split(",")]
    require([item["step"] for item in steps] == list(range(len(components))) and
            [item["component"] for item in steps] == components, f"Invalid step sequence for {order}")
    decision_from_steps = "verified"
    for item in steps:
        observed = item["observed"]
        missing = next((name for name in requirements if name not in observed), "")
        failed = next((name for name in requirements if observed.get(name) != requirements[name]), "")
        verdict = "verified"
        if missing or (failed and item["step"] == 0):
            verdict = "inconclusive"
        elif failed:
            verdict = "blocked"
        require(item["verdict"] == verdict and item["first_failed_metric"] == (missing or failed),
                f"Step verdict contradicts its observations for {order} step {item['step']}")
        if decision_from_steps == "verified":
            decision_from_steps = verdict
    return decision_from_steps


def verify_coverage(report, direction, orders):
    rows = [row for row in report["events"] if row.get("direction") == direction]
    results = [row for row in rows if row["event"] in ("trial", "pruned")]
    actual_orders = {row["order"] for row in results}
    require(len(results) == len(orders) and actual_orders == orders,
            f"{direction} results do not cover every order exactly once")
    requirements = one(report, "rehearsal")["expected"]
    examined = {}
    for row in results:
        if row["event"] == "trial":
            order = row["order"]
            steps = [item for item in rows if item["event"] == "step" and item["order"] == order]
            require(row["verdict"] == verdict_from_steps(steps, order, requirements),
                    f"Trial verdict contradicts its steps for {direction} {order}")
            examined[order] = row["verdict"]
            continue
        length = row["step"]
        proof = row["evidence_order"]
        prefix = row["prefix"].split(",")
        require(0 < length < len(row["order"].split(",")) and len(prefix) == length and
                examined.get(proof) == "blocked" and
                row["order"].split(",")[:length] == prefix and proof.split(",")[:length] == prefix,
                f"Invalid prefix for {row['order']}")
        require(not any(item["event"] == "step" and item["order"] == row["order"] for item in rows),
                f"Skipped order {row['order']} has unexpected trial steps")
        observed = step(report, direction, proof, length, "blocked")
        require(requirements[row["metric"]] == row["expected"] and
                observed[row["metric"]] == row["observed"] != row["expected"],
                f"Missing native observation behind skipped order {row['order']}")
        for earlier in range(length):
            step(report, direction, proof, earlier, "verified")
    counts = Counter(examined.values())
    decision(report, direction, "verified" if counts["verified"] else "blocked",
             next((order for order, verdict in examined.items() if verdict == "verified"), ""),
             counts["verified"], counts["blocked"], len(results) - len(examined))


def verify(reports):
    parcel = reports["PLAN", "parcel"]
    spooler = reports["PLAN", "spooler"]
    replay = reports["REPLAY", "spooler"]
    require((parcel["status"], spooler["status"], replay["status"]) == (0, 2, 2),
            "Expected verified parcel, blocked spooler rollback, and blocked replay")
    for (_, workload), report in reports.items():
        header = one(report, "rehearsal", workload=workload)
        require(header["os"] == "QNX" and header["release"].startswith("8.0"),
                f"Expected QNX 8.0 for {workload}")
        require(not any(row["event"] == "capture_error" for row in report["events"]),
                f"Incomplete native evidence for {workload}")
        expected = {row[1]: int(row[2]) for row in manifest_directives(workload) if row[0] == "expect"}
        permitted = [expected]
        if "provenance" not in report and workload in ("live", "live-broken"):
            permitted.append({"duplicate_records": 0, "missing_records": 0, "payload_errors": 0,
                              "reply_errors": 0, "phase_ok": 1})
        actual = header["expected"]
        require(all(type(value) is int for value in actual.values()) and
                any(list(actual.items()) == list(candidate.items()) for candidate in permitted),
                f"Logged requirements disagree with the manifest for {workload}")

    decision(parcel, "upgrade", "verified", "scanner,router", 1, 1)
    decision(parcel, "rollback", "verified", "router,scanner", 1, 1)
    for direction in ("upgrade", "rollback"):
        verify_coverage(parcel, direction, {"router,scanner", "scanner,router"})
    step(parcel, "upgrade", "router,scanner", 0, "verified", matching_routes=1, router_version=1, scanner_version=1)
    rejected = step(parcel, "upgrade", "router,scanner", 1, "blocked", routes_observed=0,
                    router_version=2, scanner_version=1)
    require(rejected["scanner_error"] > 0, "The old scanner did not receive a real IPC error")
    step(parcel, "upgrade", "scanner,router", 1, "verified", matching_routes=1, router_version=1, scanner_version=2)
    step(parcel, "upgrade", "scanner,router", 2, "verified", matching_routes=1, router_version=2, scanner_version=2)

    decision(spooler, "upgrade", "verified", "reader,indexer,writer", 2, 3, pruned=1)
    decision(spooler, "rollback", "blocked", "", 0, 4, pruned=2)
    spooler_orders = {",".join(order) for order in permutations(("writer", "reader", "indexer"))}
    for direction in ("upgrade", "rollback"):
        verify_coverage(spooler, direction, spooler_orders)
    step(spooler, "upgrade", "writer,reader,indexer", 1, "blocked", writer_version=2, reader_version=1,
         unsupported_record=2, unsupported_format=2, reader_exit=3)
    step(spooler, "upgrade", "reader,writer,indexer", 2, "blocked", writer_version=2, reader_version=2,
         reader_exit=0, missing_records=0, indexer_version=1, index_exit=3,
         index_unsupported_record=3, index_unsupported_format=2)
    step(spooler, "upgrade", "indexer,writer,reader", 2, "blocked", writer_version=2, reader_version=1,
         indexer_version=2, index_exit=0, missing_index_entries=0, reader_exit=3)
    for order in ("reader,indexer,writer", "indexer,reader,writer"):
        step(spooler, "upgrade", order, 3, "verified", writer_version=2, reader_version=2, indexer_version=2,
             missing_records=0, missing_index_entries=0, invalid_index_entries=0,
             stored_records=4, stored_format_2_records=1)
        one(spooler, "trial", direction="upgrade", order=order, verdict="verified")
    rollback_order = "writer,reader,indexer"
    step(spooler, "rollback", rollback_order, 0, "verified", stored_format_2_records=1, reader_exit=0)
    step(spooler, "rollback", rollback_order, 1, "verified", writer_version=1, reader_version=2,
         stored_records=2, prior_format_2_records=1, missing_records=0)
    retained = step(spooler, "rollback", rollback_order, 2, "blocked", writer_version=1, reader_version=1,
                    stored_records=3, prior_format_2_records=1, unsupported_record=1,
                    unsupported_format=2, reader_exit=3, indexer_version=2, index_exit=0)
    require(retained["missing_records"] > 0, "The retained record must actually fail to be read")
    step(spooler, "rollback", "writer,indexer,reader", 2, "blocked", writer_version=1, reader_version=2,
         reader_exit=0, indexer_version=1, index_exit=3, index_unsupported_record=1, index_unsupported_format=2)
    decision(replay, "rollback", "blocked", "", 0, 1)
    verify_coverage(replay, "rollback", {rollback_order})
    repeated = step(replay, "rollback", rollback_order, 2, "blocked", prior_format_2_records=1,
                    unsupported_record=1, unsupported_format=2, reader_exit=3)
    require(retained == repeated, "Explicit replay differed from the plan's rollback evidence")
    if ("REPLAY", "live") in reports:
        verify_live(reports["REPLAY", "live"], reports["REPLAY", "live-broken"])
        verify_pipeline(reports["PLAN", "pipeline"], reports["PLAN", "pipeline-unsafe"],
                        reviewed=("PLAN", "watchdog") in reports,
                        fail_closed="provenance" in reports["PLAN", "pipeline"])
    if ("PLAN", "watchdog") in reports:
        verify_watchdog(reports["PLAN", "watchdog"])
    if ("PLAN", "mqtt") in reports:
        verify_mqtt(reports["PLAN", "mqtt"])


def verify_mqtt(report):
    require(report["status"] == 2, "Expected a verified broker upgrade and blocked rollback")
    provenance = report.get("provenance", {})
    require(len(provenance.get("broker_sha256", [])) == 2 and
            all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in provenance["broker_sha256"]) and
            provenance["broker_sha256"][0] != provenance["broker_sha256"][1], "Missing broker build identities")
    orders = {"broker,subscriber", "subscriber,broker"}
    for direction in ("upgrade", "rollback"):
        verify_coverage(report, direction, orders)
    decision(report, "upgrade", "verified", "broker,subscriber", 2, 0)
    decision(report, "rollback", "blocked", "", 0, 2)
    for order in orders:
        step(report, "upgrade", order, 0, "verified", broker_version=1, retained_match=1, saved_db_format=3)
        step(report, "upgrade", order, 2, "verified", broker_version=2, subscriber_protocol=4, retained_match=1)
        step(report, "rollback", order, 0, "verified", broker_version=2, retained_match=1, saved_db_format=4)
        broker_step = order.split(",").index("broker") + 1
        rejected = step(report, "rollback", order, broker_step, "blocked", broker_version=1,
                        retained_match=0, broker_ready=0, saved_db_format=4, unsupported_database=1)
        require(rejected["broker_exit"] > 0, "The old broker must reject the checkpoint at startup")
    for direction, receipt in report.get("gates", {}).items():
        upgrade = direction == "upgrade"
        expected = {
            "event": "decision",
            "workload": "mqtt",
            "direction": direction,
            "verdict": "verified" if upgrade else "blocked",
            "plan": "broker,subscriber" if upgrade else "",
            "verified": 1 if upgrade else 0,
            "blocked": 0 if upgrade else 2,
            "inconclusive": 0,
            "pruned": 0,
        }
        if upgrade:
            expected.update(scope="tested_order", policy="eligible")
        actual = receipt["decision"]
        require(receipt["status"] == (0 if upgrade else 2) and isinstance(actual, dict) and
                actual.keys() == expected.keys() and all(
                    type(actual[key]) is type(value) and actual[key] == value for key, value in expected.items()),
                f"Unexpected MQTT {direction} gate decision or exit status")


def verify_watchdog(watchdog):
    require(watchdog["status"] == 0, "The watchdog workload should support both release directions")
    orders = {"worker,watchdog", "watchdog,worker"}
    for direction, safe_order, unsafe_order, initial_version in (
        ("upgrade", "watchdog,worker", "worker,watchdog", 1),
        ("rollback", "worker,watchdog", "watchdog,worker", 2),
    ):
        verify_coverage(watchdog, direction, orders)
        decision(watchdog, direction, "verified", safe_order, 1, 1)
        for order in orders:
            step(watchdog, direction, order, 0, "verified", worker_version=initial_version,
                 watchdog_version=initial_version, units_processed=1, acks=1, restarts=0, kills=0)
            step(watchdog, direction, order, 2, "verified", worker_version=3 - initial_version,
                 watchdog_version=3 - initial_version, units_processed=1, acks=1, restarts=0, kills=0)
        step(watchdog, direction, safe_order, 1, "verified", worker_version=1, watchdog_version=2,
             units_processed=1, acks=1, duplicate_units=0, missing_units=0, restarts=0, kills=0)
        rejected = step(watchdog, direction, unsafe_order, 1, "blocked", worker_version=2, watchdog_version=1,
                        units_processed=0, acks=0, duplicate_units=0, missing_units=1, restarts=1, kills=2)
        require(0 < rejected["ignored_heartbeats"] < rejected["heartbeats"],
                "The old watchdog must observe and reject real heartbeats before restarting")


def verify_live(live, broken):
    order = "handoff,activate,recover"
    for report, status in ((live, 0), (broken, 2)):
        require(report["status"] == status, "Unexpected status for the live recovery or its broken control")
        verify_coverage(report, "upgrade", {order})
        initial = step(report, "upgrade", order, 0, "verified", records_committed=2, acknowledged=2,
                       first_format_2=0, v1_reader_exit=0, v1_reader_rows=2, lost_replies=0)
        handoff = step(report, "upgrade", order, 1, "verified", records_committed=4, acknowledged=4,
                       first_format_2=0, v1_reader_exit=0, v1_reader_rows=4, lost_replies=1,
                       commits_before_reply=1, pending_record_copies=1, retried_id=3)
        cutover = step(report, "upgrade", order, 2, "verified", records_committed=6, acknowledged=6,
                       first_format_2=6, v1_reader_exit=3, v1_reader_rows=5, v1_reader_unsupported=6,
                       v2_reader_rows=6, v1_writer_rollback_ack=5)
        recovered = step(report, "upgrade", order, 3, "verified" if status == 0 else "blocked",
                         records_expected=8, records_committed=8 if status == 0 else 9, acknowledged=8,
                         duplicate_records=0 if status == 0 else 1, first_duplicate=0 if status == 0 else 7,
                         missing_records=0, payload_errors=0, reply_errors=0,
                         first_format_2=6, v1_reader_exit=3, v1_reader_unsupported=6,
                         v2_reader_rows=8 if status == 0 else 9, lost_replies=2, commits_before_reply=2,
                         pending_record_copies=1, retried_id=7, v1_writer_rollback_ack=5)
        require(initial["client_pid"] > 0 and all(row["client_pid"] == initial["client_pid"]
                for row in (handoff, cutover, recovered)), "The client must survive both writer interruptions")
        require(initial["writer_pid"] != handoff["writer_pid"] and
                cutover["writer_pid"] == cutover["writer_before_gate"] and
                cutover["writer_pid"] != recovered["writer_pid"], "Expected writer replacements and an in-place gate")
        require(one(report, "step", step=3)["first_failed_metric"] == ("" if status == 0 else "duplicate_records"),
                "Incorrect reason for the broken retry control")


def swaps(order, independent):
    for position in range(len(order) - 1):
        left, right = order[position:position + 2]
        if frozenset((left, right)) in independent:
            yield position + 1, order[:position] + (right, left) + order[position + 2:]


def model_orders(before, independent):
    # Enumerate the fixture independently and walk each equivalence class through adjacent swaps.
    eligible = set()
    for order in permutations(PIPELINE_COMPONENTS):
        positions = {component: index for index, component in enumerate(order)}
        if all(positions[first] < positions[second] for first, second in before):
            eligible.add(order)
    unseen = eligible.copy()
    representatives = {}
    ranking = {component: index for index, component in enumerate(PIPELINE_COMPONENTS)}
    def rank(order):
        return tuple(ranking[component] for component in order)

    while unseen:
        origin = min(unseen, key=rank)
        end = origin
        unseen.remove(origin)
        reachable = [origin]
        while reachable:
            member = reachable.pop()
            end = max(end, member, key=rank)
            for _, alternative in swaps(member, independent):
                require(alternative in eligible, "Commutation violates a hard constraint")
                if alternative in unseen:
                    unseen.remove(alternative)
                    reachable.append(alternative)
        representatives[origin] = end
    return len(eligible), representatives


def verify_model(report, direction, expected_verdict, reviewed, fail_closed=False):
    rows = [row for row in report["events"] if row.get("direction") == direction]
    requirements = one(report, "rehearsal")["expected"]
    edges = [row for row in rows if row["event"] == "constraint"]
    declared_edges = {(row[0], row[2], row[3]) if row[0] == "before"
                      else (row[0], *sorted(row[2:]))
                      for row in manifest_directives(one(report, "rehearsal")["workload"])
                      if row[0] in ("before", "commute") and row[1] == direction}
    logged_edges = {(row["kind"], row["first"], row["second"]) if row["kind"] == "before"
                    else (row["kind"], *sorted((row["first"], row["second"]))) for row in edges}
    require(logged_edges == declared_edges, "Logged constraints disagree with the manifest")
    before = {(row["first"], row["second"]) for row in edges if row["kind"] == "before"}
    independent = {frozenset((row["first"], row["second"])) for row in edges if row["kind"] == "commute"}
    require(bool(before) and bool(independent) and len(before) + len(independent) == len(edges),
            "Expected explicit precedence and independence declarations")
    eligible, representatives = model_orders(before, independent)
    trials = [row for row in rows if row["event"] == "trial"]
    audited = [row for row in rows if row["event"] == "commutation_audit"]
    steps = defaultdict(list)
    for row in rows:
        if row["event"] == "step":
            steps[row["order"]].append(row)
    require({tuple(row["order"].split(",")) for row in trials} == representatives.keys() and
            len(trials) == len(representatives), "Native trials skipped or repeated a representative")
    require(set(steps) == {row["order"] for row in trials} | {row["alternate"] for row in audited},
            "Native observations have no matching planner trial")
    outcomes = {order: verdict_from_steps(observed, order, requirements) for order, observed in steps.items()}
    require(all(row["verdict"] == outcomes[row["order"]] for row in trials), "Planner trial verdict disagrees")
    expected_audits = set()
    for order, end in representatives.items():
        adjacent = dict(swaps(order, independent))
        original = ",".join(order)
        expected_audits.update((original, left, ",".join(alternate), "adjacent")
                               for left, alternate in adjacent.items())
        if reviewed and end != order and end not in adjacent.values():
            expected_audits.add((original, 0, ",".join(end), "class_reverse"))
    require({(row["order"], row["left"], row["alternate"], row.get("method", "adjacent"))
             for row in audited} == expected_audits and
            len(audited) == len(expected_audits), "Missing or repeated native swap audit")
    conflicts = []
    for row in audited:
        original, alternate = outcomes[row["order"]], outcomes[row["alternate"]]
        require("inconclusive" not in (original, alternate) and
                (row["original"], row["observed"], row["result"]) ==
                (original, alternate, "agreed" if original == alternate else "counterexample"),
                "Swap audit disagrees with observed outcomes")
        if original != alternate:
            conflicts.append(row)
    coverage = one(report, "search_coverage", direction=direction)
    require((coverage["permutations"], coverage["eligible"], coverage["representatives"], coverage["native_trials"],
             coverage["audits"], coverage["counterexamples"], coverage["audit_errors"], coverage["budget_skips"]) ==
            (40320, eligible, len(trials), len(trials) + len(audited), len(audited), len(conflicts), 0, 0) and
            coverage["native_trials"] <= coverage["budget"] == 200, "Incorrect planner coverage or trial budget")
    if reviewed:
        require(coverage["unexecuted"] == eligible - coverage["native_trials"],
                "Incorrect count of orders without native trials")
    counts = Counter(row["verdict"] for row in trials)
    expected_plan = next((row["order"] for row in trials if row["verdict"] == "verified"), "")
    unexecuted = eligible - coverage["native_trials"]
    partial_block = fail_closed and unexecuted and not expected_plan and not conflicts
    independently_assessed = ("inconclusive" if conflicts or partial_block
                              else "verified" if expected_plan else "blocked")
    require(independently_assessed == expected_verdict, "Unexpected outcome for the model")
    decision(report, direction, expected_verdict, expected_plan if expected_verdict == "verified" else "",
             counts["verified"], counts["blocked"])
    if reviewed:
        result = one(report, "decision", direction=direction)
        scope = {
            "verified": "tested_order", "inconclusive": "none",
            "blocked": "declared_model" if unexecuted else "all_eligible_orders",
        }[expected_verdict]
        require((result["scope"], result["coverage"], result["unexecuted"], result["native_trials"], result["audits"])
                == (scope, "partial" if unexecuted else "complete", unexecuted, coverage["native_trials"],
                    coverage["audits"]), "Decision does not disclose the observed coverage and verdict scope")
        if partial_block:
            require(result.get("reason") == "untested_orders", "Missing reason for inconclusive search coverage")
        if fail_closed and conflicts and expected_plan:
            require(result.get("tested_plan") == expected_plan, "Missing directly tested order behind the rejected model")
    return conflicts


def verify_pipeline(pipeline, unsafe, reviewed=False, fail_closed=False):
    require((pipeline["status"], unsafe["status"]) == (3 if fail_closed else 2, 3),
            "Expected incomplete pipeline coverage and a withheld plan for the false independence claim")
    rollback = "inconclusive" if fail_closed else "blocked"
    verify_model(pipeline, "upgrade", "verified", reviewed, fail_closed)
    verify_model(pipeline, "rollback", rollback, reviewed, fail_closed)
    conflicts = verify_model(unsafe, "upgrade", "inconclusive", reviewed, fail_closed)
    verify_model(unsafe, "rollback", rollback, reviewed, fail_closed)
    require(any(row["original"] == "verified" and row["observed"] == "blocked" and
                any(item["order"] == row["alternate"] and item["step"] == row["left"] and
                    item["component"] == "archive" and item["observed"]["restore_exit"] == 3 and
                    item["first_failed_metric"] == "pipeline_errors"
                    for item in unsafe["events"] if item["event"] == "step" and item["direction"] == "upgrade")
                for row in conflicts), "Expected an observed v1 restore rejection behind the false declaration")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--html", type=Path, help="write a standalone HTML report after verification")
    parser.add_argument("--require-expanded", action="store_true", help="require the expanded rehearsal suite")
    parser.add_argument("--require-reviewed", action="store_true", help="require the watchdog and expanded audit suite")
    parser.add_argument("--require-provenance", action="store_true", help="require source, checker and manifest identities")
    parser.add_argument("--require-mqtt", action="store_true", help="require the MQTT rehearsal and both gate receipts")
    parser.add_argument("--mqtt-recovery", type=Path, metavar="CAPTURE", help="verify a separate MQTT recovery capture")
    parser.add_argument("--mqtt-recovery-adapter", type=Path, metavar="CHECKSUM",
                        help="override the recovery capture's .adapter.sha256 sidecar path")
    parser.add_argument("--rt-moms", type=Path, metavar="CAPTURE", help="verify a separate RT-MOMS QNX dry run")
    args = parser.parse_args()
    if args.mqtt_recovery_adapter and not args.mqtt_recovery:
        parser.error("--mqtt-recovery-adapter requires --mqtt-recovery")
    recovery = None
    rt_moms = None
    try:
        reports = read_report(args.evidence, args.require_expanded, args.require_reviewed,
                              args.require_provenance or args.mqtt_recovery is not None or args.rt_moms is not None,
                              args.require_mqtt or args.mqtt_recovery is not None)
        verify(reports)
        if args.mqtt_recovery:
            from mqtt_recovery import verify_recovery
            adapter_hash = args.mqtt_recovery_adapter or args.mqtt_recovery.with_suffix(".adapter.sha256")
            recovery = verify_recovery(args.mqtt_recovery, adapter_hash, reports["PLAN", "mqtt"]["provenance"])
        if args.rt_moms:
            from rt_moms import verify_rt_moms
            rt_moms = verify_rt_moms(args.rt_moms, reports["PLAN", "spooler"]["provenance"]["checker_sha256"])
        if args.html:
            from report_html import render
            args.html.write_text(render(reports, mqtt_recovery=recovery, rt_moms=rt_moms), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    provenance = next((report["provenance"] for report in reports.values()
                       if "provenance" in report), None)
    if provenance is not None:
        print("Evidence source commit:", provenance["source_commit"],
              "(recorded checker; not a check of the current Git HEAD)")
    print("PASS: one QNX checker verified parcel routing and found two spooler upgrade orders.")
    print("PASS: all six spooler rollback orders were ruled out. Explicit replay reproduced the retained-record failure.")
    print("PASS: skipped orders cite native failures on the same ordered prefix.")
    if ("REPLAY", "live") in reports:
        print("PASS: live rollback worked before record 6. Crash/retry recovered all eight IDs; broken retry duplicated ID 7.")
        print("PASS: constrained eight-component search and swap audits checked; false independence withheld a plan.")
    if ("PLAN", "watchdog") in reports:
        print("PASS: v1 watchdog restarted the v2 worker before completion; watchdog-first upgrade and worker-first rollback passed.")
    if ("PLAN", "mqtt") in reports:
        print("PASS: Mosquitto preserved retained MQTT data during upgrade; the old broker rejected the newer checkpoint.")
        if "gates" in reports["PLAN", "mqtt"]:
            print("PASS: native MQTT gate receipts confirm upgrade approval (exit 0) and rollback denial (exit 2).")
    if recovery:
        print("PASS: after the rejected downgrade, Mosquitto 1.5.6 recovered both retained payloads from the same checkpoint.")
    if rt_moms:
        print("PASS: RT-MOMS dry run blocked both live orders and verified drain, cutover, and resume.")


if __name__ == "__main__":
    main()
