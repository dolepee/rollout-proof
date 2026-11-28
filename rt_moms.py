"""Verify the RT-MOMS dry run against its recorded controls and upstream output."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re


BASE = "/system/rt-moms"
EXAMPLE = Path(__file__).resolve().parent / "examples" / "rt-moms"
REVISIONS = {
    "v2": "ca00eb69a67c64e909011ae3353ec948fbd4f3d1",
    "v3": "3e733eeb2839e77d48746a246f3138ff769c4417",
}
PUBLISHED_OUTPUTS = {
    "raw.bin": "fc25a6e26230a39f0157de85be886fbd192cf6bdfbab988e63463ff0ff421211",
    "sorted.bin": "bd1971d402237d21f964ff9cb8ab04f36fee978fce8eee3dcd720b6d345aaa88",
    "filtered.bin": "b0d97264ebe096426ddf9bcd54482ced86981b5f30d25f8e66e2e6aefe012321",
    "medians.csv": "412099b424e63327627988cab908139be5c821751d5dc888d661287ce569c574",
}
TESTS = {
    "test_shared_memory", "test_protocol", "test_median", "test_mergesort",
    "test_sensor", "test_block_loader", "test_kpi",
}
MIXED_ORDERS = {"server,client": (3, 2), "client,server": (2, 3)}
CUTOVER = "drain,cutover,resume"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_pairs(pairs, identity):
    data = dict(pairs)
    require(len(data) == len(pairs), f"Duplicate RT-MOMS {identity}")
    return data


def verify_rt_moms(path, checker_sha256):
    capture = path.read_text()

    def matches(pattern):
        return re.findall(pattern, capture, re.MULTILINE)

    require(matches(r"^RTMOMS_TARGET=(.*)$") == ["QNX 8.0.0 x86pc"] and
            matches(r"^RTMOMS_QNX_STATUS=(\d+)$") == ["0"], "Incomplete RT-MOMS run on QNX 8.0.0")
    require(matches(r"^RTMOMS_REVISION (v[23]) ([a-f0-9]{40})$") == list(REVISIONS.items()),
            "Unexpected RT-MOMS source revisions")
    hashes = unique_pairs(matches(r"^RTMOMS_SHA256 (\S+) ([a-f0-9]{64})$"), "file hashes")
    require(hashes.get(f"{BASE}/bin/rollout-proof") == checker_sha256, "RT-MOMS used a different checker")
    require(hashes.get(f"{BASE}/recording/bin/Chen2020_c1_T25_discharge.bin") ==
            "57a579753a3b505aabee482aad99467236a9b6b40357fc9503b5e35d1ffbb399" and
            hashes.get(f"{BASE}/recording/bin/channels/r1_voltage.bin") == PUBLISHED_OUTPUTS["raw.bin"],
            "Unexpected RT-MOMS recordings")
    installed = {"/system/bin/rt-moms-run": "autorun.sh", f"{BASE}/adapter": "adapter.sh"}
    installed.update((f"{BASE}/{name}", name) for name in ("common.sh", "online.conf", "coordinated.conf"))
    for guest_path, filename in installed.items():
        require(hashes.get(guest_path) == sha256((EXAMPLE / filename).read_bytes()).hexdigest(),
                f"RT-MOMS guest copy differs from the codelab for {filename}")
    for role in ("client", "server"):
        variants = [hashes.get(f"{BASE}/bin/v{n}/sortmed-{role}") for n in (2, 3)]
        require(all(variants) and variants[0] != variants[1], f"Missing two distinct RT-MOMS {role} binaries")

    test_rows = matches(
        r"^RTMOMS_MODULE protocol=(v[23]) (test_\w+) exit=0\n"
        r"(?:[^\n]*\n){0,4}[^\n]*?(\d+) checks, 0 (?:failed, 0 skipped|failures)$"
    )
    totals = {}
    for version in REVISIONS:
        tests = unique_pairs([(name, int(count)) for actual, name, count in test_rows if actual == version],
                             f"{version} module runs")
        require(tests.keys() == TESTS and all(tests.values()), f"Incomplete RT-MOMS {version} module checks")
        totals[version] = sum(tests.values())
    require(matches(r"^RTMOMS_MODULE protocol=v[23] test_\w+ exit=(\d+)$") == ["0"] * 14 and
            matches(r"^RTMOMS_STARTUP_WAIT_V3=(\d+)$") == ["0"] and
            matches(r"^RTMOMS_SOAK_V3=(\d+)$") == ["0"] and
            matches(r"^soak: (.*)$") == ["20 runs, all completed, all with identical medians"] and
            matches(r"^client-wait-test: (.*)$") == ["both cases pass"], "Incomplete RT-MOMS upstream checks")

    outputs = defaultdict(dict)
    for case, filename, digest in matches(r"^RTMOMS_OUTPUT (\S+) (\S+) sha256=([a-f0-9]{64})$"):
        require(filename not in outputs[case], f"Duplicate RT-MOMS output for {case} and {filename}")
        outputs[case][filename] = digest
    requests = unique_pairs(matches(r"^RTMOMS_REQUEST (\S+) exit=(\d+)$"), "request receipts")

    def complete(case, reference=None):
        prefix = rf"^RTMOMS_CLIENT {re.escape(case)} "
        pulses = matches(prefix + r"pulse: job=(\d+) ")
        jobs = matches(prefix + r"job=(\d+) samples=\d+ ")
        samples = matches(prefix + r"recording complete: samples=(\d+) ")
        require(requests.get(case) == "0" and outputs[case].keys() == PUBLISHED_OUTPUTS.keys() and
                pulses == jobs == ["1", "2", "3", "4"] and samples == ["60000"],
                f"Incomplete RT-MOMS request {case}")
        require(reference is None or outputs[case] == reference, f"RT-MOMS output differs from its reference for {case}")

    for version in REVISIONS:
        for channel in ("voltage", "current", "temperature", "time"):
            complete(f"control-{version}-{channel}", PUBLISHED_OUTPUTS if channel == "voltage" else None)

    events = [json.loads(line) for line in capture.splitlines() if line.startswith("{")]
    decisions = [row for row in events if row["event"] == "decision"]
    require(matches(r"^RTMOMS_GATE (\S+) exit=(\d+)$") == [("online-search", "2"), ("coordinated", "0")] and
            [(row["workload"], row["direction"], row["verdict"], row["plan"], row["verified"], row["blocked"],
              row["inconclusive"], row["pruned"]) for row in decisions] ==
            [("rt-moms-online", "upgrade", "blocked", "", 0, 2, 0, 0),
             ("rt-moms-coordinated", "upgrade", "verified", CUTOVER, 1, 0, 0, 0)] and
            decisions[1].get("scope") == "tested_order" and decisions[1].get("policy") == "eligible",
            "Unexpected RT-MOMS gate decisions")
    require(not any(row["event"] == "capture_error" for row in events), "Incomplete RT-MOMS gate observations")
    steps = defaultdict(list)
    for row in events:
        if row["event"] == "step":
            steps[row["order"]].append(row)
    require(set(steps) == MIXED_ORDERS.keys() | {CUTOVER}, "Missing RT-MOMS rehearsal steps")
    errors = matches(r"^RTMOMS_CLIENT (\S+)-step1-s([23])-c([23]) shm_region: (incompatible shared-memory header)$")
    require(len(errors) == 2 and {(int(server), int(client)) for _, server, client, _ in errors} ==
            set(MIXED_ORDERS.values()), "Both native RT-MOMS shared-memory rejections are required")
    failure_details = []
    for order, versions in MIXED_ORDERS.items():
        server, client = versions
        trial, _, _, error = next(row for row in errors if tuple(map(int, row[1:3])) == versions)
        request = f"{trial}-step1-s{server}-c{client}"
        require(requests.get(request) == "1" and request not in outputs, f"Unexpected output for blocked order {order}")
        complete(f"{trial}-step0-s2-c2", PUBLISHED_OUTPUTS)
        complete(f"{trial}-step2-s3-c3", PUBLISHED_OUTPUTS)
        require([(row["step"], row["component"], row["verdict"], row["first_failed_metric"], row["observed"])
                 for row in steps[order]] ==
                [(0, "baseline", "verified", "", {"complete": 1, "result_match": 1, "request_preserved": 1}),
                 (1, order.split(",")[0], "blocked", "complete", {"complete": 0, "result_match": 0}),
                 (2, order.split(",")[1], "verified", "", {"complete": 1, "result_match": 1})],
                f"Unexpected RT-MOMS steps for {order}")
        failure_details.append({"order": order, "server": server, "client": client, "error": error})
    require(len({row[0] for row in errors}) == 2, "RT-MOMS live orders must use separate trials")

    drained = matches(r"^RTMOMS_DRAIN trial=(\S+) old_completed=1 pending=voltage-queued$")
    cutover = matches(r"^RTMOMS_CUTOVER trial=(\S+) admission=paused pending=voltage-queued$")
    resumed = matches(r"^RTMOMS_RESUME trial=(\S+) completed=voltage-queued pending=0 elapsed_guest_ms=(\d+)$")
    require(len(drained) == len(cutover) == len(resumed) == 1 and drained[0] == cutover[0] == resumed[0][0] and
            drained[0] not in {row[0] for row in errors}, "RT-MOMS admission and queue receipts disagree")
    trial = drained[0]
    complete(f"{trial}-drained-v2", PUBLISHED_OUTPUTS)
    complete(f"{trial}-step3-s3-c3", PUBLISHED_OUTPUTS)
    require([(row["step"], row["component"], row["verdict"]) for row in steps[CUTOVER]] ==
            [(0, "baseline", "verified"), (1, "drain", "verified"),
             (2, "cutover", "verified"), (3, "resume", "verified")], "Incomplete RT-MOMS cutover steps")
    for row in steps[CUTOVER]:
        expected = {"request_preserved": 1}
        if row["component"] in ("baseline", "resume"):
            expected.update(complete=1, result_match=1)
        require(row["observed"] == expected, f"Unexpected RT-MOMS observation at {row['component']}")

    return {"revisions": REVISIONS, "test_counts": totals, "failures": failure_details,
            "cutover": CUTOVER, "output_count": len(PUBLISHED_OUTPUTS), "elapsed_ms": int(resumed[0][1]),
            "capture": capture}
