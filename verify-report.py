#!/usr/bin/env python3
"""Check native observations and decisions from the packaged QNX rehearsal."""

import argparse
from collections import Counter
from itertools import permutations
import json
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_report(path):
    current = None
    reports = {}
    final = False
    for line in path.read_text().splitlines():
        if line.startswith(("ROLLOUT_PLAN_BEGIN=", "ROLLOUT_REPLAY_BEGIN=")):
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
        elif line == "ROLLOUT_QEMU_STATUS=0":
            require(current is None and not final, "Unexpected final status marker")
            final = True
    require(final and current is None, "QNX guest did not finish the complete rehearsal")
    require(set(reports) == {("PLAN", "parcel"), ("PLAN", "spooler"), ("REPLAY", "spooler")},
            "Expected both native plans and the blocked rollback replay")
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
            components = ["baseline", *order.split(",")]
            steps = [item for item in rows if item["event"] == "step" and item["order"] == order]
            require([item["step"] for item in steps] == list(range(len(components))) and
                    [item["component"] for item in steps] == components,
                    f"Invalid step sequence for {direction} {order}")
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
                        f"Step verdict contradicts its observations for {direction} {order} step {item['step']}")
                if decision_from_steps == "verified":
                    decision_from_steps = verdict
            require(row["verdict"] == decision_from_steps,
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--html", type=Path, help="write a standalone HTML report after verification")
    args = parser.parse_args()
    try:
        reports = read_report(args.evidence)
        verify(reports)
        if args.html:
            from report_html import render
            args.html.write_text(render(reports), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    print("PASS: one QNX checker verified parcel routing and found two spooler upgrade orders.")
    print("PASS: all six spooler rollback orders were ruled out. Explicit replay reproduced the retained-record failure.")
    print("PASS: skipped orders cite native failures on the same ordered prefix.")


if __name__ == "__main__":
    main()
