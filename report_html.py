"""Render the verified native rehearsal as a standalone HTML report."""

from html import escape
import json
from pathlib import Path


def safe(value):
    return escape(str(value))


def order_text(order):
    return " → ".join(part.title() for part in order.split(","))


def events(report, event, **filters):
    return [row for row in report["events"] if row["event"] == event and
            all(row.get(key) == value for key, value in filters.items())]


def decision(report, direction):
    return events(report, "decision", direction=direction)[0]


def result_row(workload, entry):
    status = entry["verdict"]
    plan = order_text(entry["plan"]) if entry["plan"] else "No verified order"
    return (f'<tr><th scope="row">{safe(workload)} <span>{safe(entry["direction"])}</span></th>'
            f'<td><span class="status {safe(status)}">{safe(status.title())}</span></td>'
            f'<td>{safe(plan)}</td></tr>')


def timeline(report, order):
    rows = events(report, "step", direction="upgrade", order=order)
    items = []
    for row in rows:
        if not row["step"]:
            continue
        stats = row["observed"]
        total = stats["stored_records"]
        read = total - stats["missing_records"]
        indexed = total - stats["missing_index_entries"]
        blocked = row["verdict"] == "blocked"
        state = "blocked" if blocked else "verified"
        items.append(
            f'<li class="{state}"><strong>Update {safe(row["component"])}</strong>'
            f'<span>{safe(read)}/{safe(total)} read · {safe(indexed)}/{safe(total)} indexed</span></li>')
        if blocked:
            break
    return "<ol>" + "".join(items) + "</ol>"


def pruning_rows(spooler):
    labels = {
        "current_record_reads": "required reads of the new record",
        "current_record_indexed": "required index entries for the new record",
    }
    return "".join(
        f'<li><strong>{safe(row["direction"].title())} {safe(order_text(row["order"]))}</strong>'
        f'<p>The tested prefix <code>{safe(order_text(row["prefix"]))}</code> produced '
        f'{safe(row["observed"])} of {safe(row["expected"])} '
        f'{safe(labels.get(row["metric"], row["metric"]))}. '
        f'Evidence comes from step {safe(row["step"])} of '
        f'<code>{safe(order_text(row["evidence_order"]))}</code>.</p></li>'
        for row in events(spooler, "pruned"))


def mqtt_recovery_section(recovery):
    if recovery is None:
        return ""
    checkpoint = recovery["checkpoint"]
    payloads = "".join(f'<tr><th scope="row"><code>{safe(row["topic"])}</code></th>'
                       f'<td><code>{safe(row["payload"])}</code></td></tr>' for row in recovery["subscribers"])
    return f"""
    <div class="recovery-proof">
    <h3 id="mqtt-recovery">Recover both messages by restarting 1.5.6</h3>
    <p>In a separate native QNX rehearsal, the old broker acknowledged the first retained message.
    After the upgrade, 1.5.6 acknowledged a second message and saved both to format {safe(checkpoint["format"])}.
    The downgrade exited {safe(recovery["rollback_exit"])}. Restarting 1.5.6 on the same database recovered both payloads.
    Two fresh subscriber processes verified delivery. Both publishes preceded the downgrade.</p>
    <table class="gate-results"><caption>Retained payloads recovered after restart</caption>
      <thead><tr><th scope="col">Topic</th><th scope="col">Payload</th></tr></thead>
      <tbody>{payloads}</tbody>
    </table>
    <details>
      <summary>Inspect the unchanged database and native recovery log</summary>
      <p>Path <code>{safe(checkpoint["path"])}</code>, device {safe(checkpoint["device"])},
      inode {safe(checkpoint["inode"])} and SHA-256 <code>{safe(checkpoint["sha256"])}</code>
      matched across all four observations around the failed downgrade and restart.</p>
      <pre><code>{safe(recovery["capture"])}</code></pre>
    </details>
    </div>"""


def rt_moms_section(result):
    if result is None:
        return ""
    revisions = result["revisions"]
    tests = result["test_counts"]
    rows = []
    for failure in result["failures"]:
        first = failure["order"].split(",")[0].title()
        rows.append(f'<tr><th scope="row">{first} first</th>'
                    f'<td>v{failure["server"]} server · v{failure["client"]} client</td>'
                    f'<td><span class="status blocked">Blocked</span> <code>{safe(failure["error"])}</code></td></tr>')
    return f"""
  <section id="rt-moms" aria-labelledby="rt-moms-heading">
    <h2 id="rt-moms-heading">RT-MOMS · QNX dry run</h2>
    <p>In an internal QNX 8.0.0 x86-64 QEMU dry run, the matched protocol v2 and v3 pairs passed
    {tests["v2"]:,} and {tests["v3"]:,} module checks respectively. Both processed all four recording channels.
    The v3 pair also passed the upstream startup-wait check and 20-run soak.</p>
    <table class="gate-results"><caption>Both live orders failed at the first replacement</caption>
      <thead><tr><th scope="col">Order</th><th scope="col">Mixed versions</th><th scope="col">Observed result</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>
    <p>The server writes its protocol version into the shared-memory header. The client expects its own
    version and exits 1 on a mismatch before writing any output. The live upgrade gate returned exit 2.</p>
    <h3>Drain, cut over, then resume</h3>
    <p>The test harness paused new admissions, let the v2 request finish, and held one queued request
    while switching both processes to v3. Resuming admission ran the queued request on the matched v3 pair.
    Each completed four blocks and 60,000 samples. Both sets of outputs matched all {result["output_count"]}
    published voltage files byte for byte. The coordinated gate returned exit 0.</p>
    <details>
      <summary>Inspect revisions, queue receipts, and native output hashes</summary>
      <p>Protocol v2 <code>{safe(revisions["v2"])}</code><br>
      Protocol v3 <code>{safe(revisions["v3"])}</code></p>
      <p>{result["elapsed_ms"]} ms of guest time elapsed from closing admissions to completing the queued request.</p>
      <pre><code>{safe(result["capture"])}</code></pre>
    </details>
  </section>"""


def expanded_sections(reports, mqtt_recovery=None, rt_moms=None):
    if ("REPLAY", "live") not in reports:
        return ""
    live = reports["REPLAY", "live"]
    broken = reports["REPLAY", "live-broken"]
    pipeline = reports["PLAN", "pipeline"]
    unsafe = reports["PLAN", "pipeline-unsafe"]
    cutover = events(live, "step", component="activate")[0]["observed"]
    recovery = events(live, "step", component="recover")[0]["observed"]
    duplicate = events(broken, "step", component="recover")[0]["observed"]
    examples = events(unsafe, "commutation_audit", result="counterexample")
    example = next(row for row in examples if row["original"] == "verified" and row["observed"] == "blocked")
    watchdog_section = ""
    if ("PLAN", "watchdog") in reports:
        watchdog = reports["PLAN", "watchdog"]
        rejected = events(watchdog, "step", direction="upgrade", order="worker,watchdog", step=1)[0]["observed"]
        watchdog_section = f"""
  <section aria-labelledby="watchdog-heading">
    <h2 id="watchdog-heading">Independent workload · Watchdog and worker</h2>
    <p>The v1 watchdog discarded {safe(rejected["ignored_heartbeats"])} fast heartbeats and restarted the v2 worker
    before completion. The separate unit ledger was empty. Upgrading the watchdog first allowed the same unit to
    finish exactly once. Rolling back the worker first also passed.</p>
  </section>"""
    mqtt_section = ""
    if ("PLAN", "mqtt") in reports:
        mqtt = reports["PLAN", "mqtt"]
        rollback = events(mqtt, "step", direction="rollback", order="broker,subscriber", step=1)[0]["observed"]
        gate_summary = ""
        if "gates" in mqtt:
            upgrade_gate = mqtt["gates"]["upgrade"]
            rollback_gate = mqtt["gates"]["rollback"]
            gate_summary = f"""
    <table class="gate-results"><caption>Verified native gate decisions</caption>
      <thead><tr><th scope="col">Direction</th><th scope="col">Decision</th><th scope="col">Exit code</th></tr></thead>
      <tbody>
        <tr><th scope="row">Upgrade</th><td><span class="status verified">Approved</span>
          {safe(order_text(upgrade_gate["decision"]["plan"]))}</td><td>{safe(upgrade_gate["status"])}</td></tr>
        <tr><th scope="row">Rollback</th><td><span class="status blocked">Blocked</span>
          Both orders failed</td><td>{safe(rollback_gate["status"])}</td></tr>
      </tbody>
    </table>"""
        mqtt_section = f"""
  <section id="mqtt" aria-labelledby="mqtt-heading">
    <h2 id="mqtt-heading">Upstream service · Eclipse Mosquitto</h2>
    <p>The 1.5.6 broker delivered the retained MQTT payload after opening the earlier database.
    Rolling back to 1.5.5 failed at startup on saved format {safe(rollback["saved_db_format"])}
    (exit {safe(rollback["broker_exit"])}). The subscriber received no retained message.
    The same checker tried both orders in each direction.</p>
    {gate_summary}
    {mqtt_recovery_section(mqtt_recovery)}
  </section>"""
    coverage_rows = ""
    for row in events(pipeline, "search_coverage"):
        direction = row["direction"]
        verdict = decision(pipeline, direction)
        label = {"verified": "Verified order", "blocked": "Blocked under model",
                 "inconclusive": "Inconclusive"}[verdict["verdict"]]
        coverage_rows += (
            f'<tr><th scope="row">{safe(direction.title())}</th>'
            f'<td>{row["eligible"]:,} of {row["permutations"]:,}</td>'
            f'<td>{safe(row["representatives"])}</td><td>{safe(row["native_trials"])}</td>'
            f'<td>{row.get("unexecuted", row["eligible"] - row["native_trials"]):,}</td>'
            f'<td><span class="status {safe(verdict["verdict"])}">{safe(label)}</span></td></tr>'
        )
    plan = decision(pipeline, "upgrade")["plan"]
    return f"""
  <section id="live" class="hero" aria-labelledby="live-heading">
    <div>
      <p class="status blocked">Live spool · rollback blocked after cutover</p>
      <h2 id="live-heading">Roll forward after the format switch.</h2>
      <p>The v1 reader rejected record {safe(cutover["v1_reader_unsupported"])} after v2 switched storage formats.
      The rehearsal killed the v2 writer after it committed record {safe(recovery["retried_id"])}.
      The same QNX IPC client reconnected to v2 and retried. The independent reader found no duplicate or missing records.
      The broken retry duplicated record {safe(duplicate["first_duplicate"])}.</p>
    </div>
    <dl class="facts">
      <div><dt>v1 rollback still worked through</dt><dd>Record {safe(cutover["v1_writer_rollback_ack"])}</dd></div>
      <div><dt>Recovered after the writer crash</dt><dd>{safe(recovery["v2_reader_rows"])} records</dd>
      <p>Checked independently, exactly once</p></div>
    </dl>
  </section>
  {mqtt_section}
  {rt_moms_section(rt_moms)}
  {watchdog_section}
  <section id="planner" aria-labelledby="planner-heading">
    <h2 id="planner-heading">Eight-component release search</h2>
    <table><thead><tr><th scope="col">Direction</th><th scope="col">Allowed by policy</th>
    <th scope="col">Representative orders</th><th scope="col">Native runs with audits</th>
    <th scope="col">Eligible orders without a trial</th><th scope="col">Verdict</th></tr></thead>
    <tbody>{coverage_rows}</tbody></table>
    <p>Verified upgrade <code>{safe(order_text(plan))}</code></p>
    <p>The upgrade verdict uses its recorded native run. The table shows the orders the checker ran and the
    eligible orders it did not run.</p>
    <details>
      <summary>See the false independence claim</summary>
      <p><code>{safe(order_text(example["order"]))}</code> passed. The adjacent swap
      <code>{safe(order_text(example["alternate"]))}</code> failed when the old restore worker read a new archive.
      The planner withheld its recommendation for that model.</p>
    </details>
  </section>"""


def render(reports, mqtt_recovery=None, rt_moms=None):
    parcel = reports["PLAN", "parcel"]
    spooler = reports["PLAN", "spooler"]
    replay = reports["REPLAY", "spooler"]
    version = events(spooler, "rehearsal")[0]["release"]
    upgrade = decision(spooler, "upgrade")
    rollback = decision(spooler, "rollback")
    rollback_test = events(replay, "trial", direction="rollback")[0]
    blocked_step = next(row for row in events(replay, "step", verdict="blocked"))
    retained = blocked_step["observed"]
    rejected = "reader,writer,indexer"
    orders = rollback["blocked"] + rollback["pruned"]
    summaries = "".join(result_row(label, decision(data, direction))
                        for label, data in (("Parcel routing", parcel), ("Log spooler", spooler))
                        for direction in ("upgrade", "rollback"))
    raw = "\n".join(json.dumps(row, separators=(",", ":"))
                    for key, report in reports.items()
                    for row in [{"rehearsal": key[0], "status": report["status"]}, *report["events"],
                                *({"event": "gate_receipt", **gate} for gate in report.get("gates", {}).values())])
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    expanded = expanded_sections(reports, mqtt_recovery, rt_moms)
    expansion_nav = '<a href="#live">Release decision</a>' if expanded else ""
    if ("PLAN", "mqtt") in reports:
        expansion_nav += '<a href="#mqtt">Mosquitto</a>'
    if rt_moms:
        expansion_nav += '<a href="#rt-moms">RT-MOMS</a>'
    if expanded:
        expansion_nav += '<a href="#planner">Planner</a>'
    provenance = spooler.get("provenance")
    identity = ""
    if provenance:
        identity = (f'<details><summary>Native build identity</summary><p>Source commit '
                    f'<code>{safe(provenance["source_commit"])}</code></p>'
                    f'<p>Checker SHA-256 <code>{safe(provenance["checker_sha256"])}</code></p></details>')
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Native QNX evidence for verified upgrade orders and a spooler rollback blocked by retained data.">
<title>Rollout Proof · QNX rehearsal</title>
<style>{css}</style>
</head>
<body>
<a class="skip" href="#main">Skip to results</a>
<header>
  <div class="wrap masthead">
    <div><p class="platform">Native QNX {safe(version)} · x86-64 QEMU</p><h1>Rollout Proof</h1></div>
    <nav aria-label="Report sections">{expansion_nav}<a href="#comparison">Compare orders</a><a href="#replay">Replay</a></nav>
  </div>
</header>
<main id="main" class="wrap">
  {expanded}
  {rt_moms_section(rt_moms) if not expanded else ""}
  <section class="hero" aria-labelledby="rollback-heading">
    <div>
      <p class="status blocked">Spooler rollback blocked</p>
      <h2 id="rollback-heading">The old reader rejects a retained record.</h2>
      <p>After the writer returned to v1, the v2 reader still read every record. At step {safe(blocked_step["step"])},
      the v1 reader hit retained record {safe(retained["unsupported_record"])}, which was still in format {safe(retained["unsupported_format"])}.</p>
    </div>
    <dl class="facts">
      <div><dt>Rollback orders ruled out</dt><dd>{safe(orders)} of {safe(orders + rollback["verified"] + rollback["inconclusive"])}</dd>
      <p>{safe(rollback["blocked"])} observed failures · {safe(rollback["pruned"])} excluded by prefix</p></div>
      <div><dt>Reader exit on replay</dt><dd>{safe(retained["reader_exit"])}</dd></div>
    </dl>
  </section>
  <section aria-labelledby="decisions-heading">
    <h2 id="decisions-heading">Release decisions</h2>
    <table><thead><tr><th scope="col">Workload</th><th scope="col">Verdict</th><th scope="col">Verified order</th></tr></thead>
    <tbody>{summaries}</tbody></table>
  </section>
  <section id="comparison" aria-labelledby="comparison-heading">
    <h2 id="comparison-heading">What happens when the writer goes second?</h2>
    <div class="comparison">
      <article>
        <h3><span class="status verified">Verified</span> {safe(order_text(upgrade["plan"]))}</h3>
        {timeline(spooler, upgrade["plan"])}
      </article>
      <article>
        <h3><span class="status blocked">Blocked</span> {safe(order_text(rejected))}</h3>
        {timeline(spooler, rejected)}
        <p>The v2 reader decoded every record. The v1 indexer failed to index the new format-2 record.</p>
      </article>
    </div>
    <details>
      <summary>Why the checker skipped {safe(upgrade["pruned"] + rollback["pruned"])} orders</summary>
      <p>Each skipped order begins with the same component changes as a directly observed failure in a deterministic rehearsal.</p>
      <ul>{pruning_rows(spooler)}</ul>
    </details>
  </section>
  <section id="replay" aria-labelledby="replay-heading">
    <h2 id="replay-heading">Replay the blocked rollback</h2>
    <p>Run this in the packaged QNX guest. The replay reproduced the same rejection and returned checker exit {safe(replay["status"])}.</p>
    <pre><code>/system/rollout-proof/bin/rollout-proof verify /system/rollout-proof/workloads/spooler.conf rollback {safe(rollback_test["order"].replace(",", " "))}</code></pre>
    {identity}
    <details><summary>Inspect all native observations</summary><pre><code>{safe(raw)}</code></pre></details>
  </section>
</main>
</body>
</html>
"""
