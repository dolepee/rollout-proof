# Rollout Proof for QNX

Rollout Proof rehearses process upgrades, rollbacks, and recovery on QNX OS 8.0. Start with Mosquitto. The tested upgrade kept the retained message, both rollback orders failed after a database format change, and restarting the newer broker recovered both retained messages. The codelab shows the release decision, then how to reproduce it. [Mosquitto codelab](examples/mqtt/README.md)

## Verify it without a QNX licence

Check the three recorded recovery choices with Python 3. No SDK, simulator or network access is needed:

```sh
python3 verify-recovery-choices.py
```

The in-place downgrade recovered **0/2** retained messages; the pre-upgrade backup started but recovered **1/2**; restarting the newer broker on the existing checkpoint recovered **2/2**. The tool verifies the original suite **and** a separate backup comparison; it does not run a new QNX guest. See [which evidence it checked](docs/recovery-choices.md).

## Point it at your own components

[Using Rollout Proof on your release](docs/using-rollout-proof.md) documents the
manifest directives, the adapter contract (`<adapter> upgrade|rollback
<component>...`, observations printed as `step metric value`), and the exit
codes (`0` verified, `2` blocked, `3` inconclusive). Start from
`workloads/mqtt.conf` and swap the adapter.

## Verify the clean-checkout QNX run

The [clean-checkout capture](evidence/qnx-8.0.0-clean-checkout.txt) records the full suite on QNX OS 8.0.0 in x86-64 QEMU, including both native Mosquitto gate decisions. A separate [recovery capture](evidence/qnx-8.0.0-mqtt-recovery.txt) shows both retained messages coming back after the old broker rejected rollback and 1.5.6 restarted on the same database.

```sh
python3 verify-report.py evidence/qnx-8.0.0-clean-checkout.txt --require-mqtt --require-provenance \
    --mqtt-recovery evidence/qnx-8.0.0-mqtt-recovery.txt --html rollout-report.html
```

This command verifies the suite, both MQTT gate receipts, and the broker recovery. Open the standalone `rollout-report.html` in a browser. The Mosquitto codelab shows how to rebuild the guests and replay the results. [Mosquitto codelab](examples/mqtt/README.md)

- **Mosquitto.** Both tested upgrades preserved the retained message. Mosquitto 1.5.5 rejected the format-4 database written by 1.5.6, so both rollback orders were blocked. Restarting 1.5.6 recovered the retained messages accepted before and after the upgrade from the same database.
- **Live recovery.** The old writer accepted record 5. After the format change, the old reader rejected record 6. The same client recovered all eight IDs after a writer crash. The broken retry duplicated record 7.
- **Watchdog.** The v1 watchdog restarted a v2 worker before it completed a unit. Watchdog-first upgrade and worker-first rollback both passed.
- **Planner coverage.** Per direction, 84 of the 6,720 policy-eligible orders ran on QNX, including 68 swap audits. The remaining 6,636 orders were unexecuted. The upgrade order passed its own trial. Rollback was inconclusive because eligible orders were left untested. A false independence declaration produced two counterexamples and the checker withheld a recommendation.

## Build and run in QEMU

Use a licensed QNX SDP 8.0 installation with the QNX SQLite Database package on an x86-64 Linux build host. The QEMU runner needs `qemu-system-x86_64`, Perl, and Python 3.

```sh
. "$HOME/qnx800/qnxsdp-env.sh"
bash build-image.sh
bash run-image.sh build/qemu/output
python3 verify-report.py build/qemu/output/evidence.log --require-reviewed --require-provenance --html rollout-report.html
```

When QEMU runs on a separate host, copy all three image files (`ifs.bin`, `disk-qemu`, and `disk-qemu.vmdk`) together to that host and point `run-image.sh` at their directory. Set `ROLLOUT_QEMU` to the emulator path if it is outside `PATH`. The source package requires your own licensed SDK and target build.

The QNX boot runs the original parcel and spooler controls, the live spool and its broken retry, the independent watchdog workload, and both eight-component planner models with the same `rollout-proof` binary. The verifier recomputes stage verdicts and planner coverage from the evidence. The [Mosquitto codelab](examples/mqtt/README.md) adds the upstream brokers and checks their upgrade and rollback gates.

Build from a clean Git checkout. When building from a Git archive, set `ROLLOUT_SOURCE_COMMIT` to the archive's full commit SHA. A native run records that source identity, the manifest digests, and the checker digest. The guest hashes the deployed checker with the SDK's OpenSSL utility. The verifier checks the target digest and compares the workload requirements and manifest digests with the checkout.

The runner reserves the image directory while QEMU is active. It gives the guest six minutes by default. Set `ROLLOUT_QEMU_TIMEOUT_SECONDS` to allow longer on your build host. A failed run saves its logs under `failed-run.*/logs` beside the previous successful evidence. Check the runner exit status before treating a log as a new result.

## Rehearse upstream services

The [Mosquitto codelab](examples/mqtt/README.md) builds two published Eclipse Mosquitto releases with the QNX SDK, then runs the same checker against a retained MQTT message. The broker releases implement different persistence formats. The subscriber checks recoverability through the MQTT socket.

The optional RT-MOMS rehearsal uses two pinned upstream revisions to compare matched-version functional checks, mixed-version failures, and a coordinated cutover. It requires locally supplied inputs and generates a new capture. [RT-MOMS rehearsal](examples/rt-moms/README.md)

## Run an individual rehearsal

In a QNX guest with the binaries and workload manifests installed, run:

```sh
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/parcel.conf
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/spooler.conf
/system/rollout-proof/bin/rollout-proof verify /system/rollout-proof/workloads/spooler.conf rollback writer reader indexer
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/pipeline.conf
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/watchdog.conf
ROLLOUT_SCRATCH=/data /system/rollout-proof/bin/rollout-proof verify /system/rollout-proof/workloads/live.conf upgrade handoff activate recover
```

`plan` evaluates upgrade and rollback permutations. `verify` replays a single order for diagnosis.

For CI or a release check, run `rollout-proof gate MANIFEST upgrade|rollback [COMPONENT...]` on QNX. Supply the proposed order to enforce its precedence rules and rehearse it once. Omit the order to search for a passing plan in the selected direction. Exit 0 approves the tested order in that direction. Exit 2 blocks the requested direction or order. Exit 3 means the result is inconclusive, and exit 1 indicates invalid usage or setup. Keep the gate output with the tested artifacts and configuration.

## What the workloads prove

| Workload | Observation | Expected decision |
| --- | --- | --- |
| Parcel routing | Old and new router binaries exchange native QNX IPC with a scanner process. A downstream pipe records the actual simulated destination separately from the router's IPC reply. | Upgrade scanner first. Roll back router first. Router-first upgrade loses a dispatch. |
| Log spooler | Versioned writers append records. Readers decode them, while a separate indexer builds an on-disk ID-to-offset index. The observer checks actual index offsets against the records they locate. | Upgrade the reader and indexer in either order, then the writer. Rule out all six rollback orders after a format-2 record is retained. |
| Live SQLite spool | One client sends numbered requests over QNX IPC. SQLite transactions survive two writer process interruptions on the QNX data partition. Old and new reader binaries reopen the same data. An independent query checks every committed ID and payload. | Restoring v1 still works at record 5. The v1 reader rejects record 6 after activating format 2. Rolling forward and retrying record 7 completes with exactly eight unique records. The broken retry stores ID 7 twice. |
| Eight-component spool pipeline | The original reader, indexer, and writer run alongside an archiver, restorer, exporter, importer, and auditor. The observer compares restored and imported data byte for byte with the original spool. | Find a working upgrade and report inconclusive rollback when the sampled orders fail and eligible alternatives remain. Withhold a recommendation when a native swap falsifies a claimed independence relationship. |
| Watchdog and worker | Saint specified an independent workload with two timer cadences, a supervisor restart, and an exactly-once completion contract. The worker sends QNX timer pulses. The adapter compares acknowledgments and restart counts against completions in a separate ledger. | The v1 watchdog has a 200 ms minimum inter-pulse interval and treats consecutive 50 ms heartbeats as noise. It restarts the v2 worker before it completes. Upgrade the watchdog first and roll back the worker first. |

The spooler resets its scratch state between candidate orders and retains it between steps of each order. For the writer-first rollback, the old writer appends format 1 and all records remain readable. Replacing the reader with v1 then fails on retained record 1, still in format 2. The index remains valid at that step. During upgrade, updating the writer while only the reader has been upgraded fails independently on the old indexer, even though the reader still reads the new record.

## Declare a workload

A manifest names a local adapter, two to eight components, and the observable counts that must match at each step. The spooler requires each retained record to be readable and indexed to the correct offset. The live manifest uses three named actions in a fixed rehearsal, run with `verify`. Use `ROLLOUT_SCRATCH` to choose its test volume.

The checker invokes a fresh adapter for each candidate with `upgrade` or `rollback` and the component names in the candidate order. The adapter must start the relevant endpoint, change one component per boundary, and emit `STEP METRIC VALUE` lines to stdout. Step 0 is the healthy baseline for that candidate. Each later step follows the replacement of one component. An observed violation after a healthy baseline is enough to block the order. The checker reports an inconclusive trial when missing or malformed observations prevent a decision.

`prune deterministic-prefixes` opts in to skipping orders whose exact ordered prefix already failed a measured requirement in another trial in the same direction. Use it for adapters that reproduce their starting state, inputs, and per-step effects for the same prefix, independently of the later components in the order. The report records the skipped order, failed prefix, and actual observation that supports the decision. Inconclusive trials supply no pruning evidence. `verify` runs the requested order directly.

## Constrain the search

Declare the components before their constraints. `before upgrade A B` requires A to be upgraded before B. `commute rollback A B` asserts that adjacent replacements of A and B during rollback can exchange places without changing whether the trial passes. Upgrade and rollback declarations are independent. The planner rejects cycles and commute declarations for pairs ordered by a precedence chain.

The planner searches one representative of each class of orders reachable by declared adjacent swaps. Independence is pairwise. Declaring that A commutes with B and B commutes with C leaves the relative order of A and C significant. The checker audits each permitted adjacent swap from the representative and also runs the last order in the class if it has not run it already. The evidence records permutations, policy-eligible orders, representatives, native trials, eligible orders without a trial, and audit disagreements.

Disagreement, missing audit evidence, or exhaustion of the per-direction `budget` with work remaining returns exit 3 and withholds the affected plan. If all sampled orders fail and eligible orders remain untested, the checker also returns exit 3 with reason `untested_orders`. When an observed passing order exists but the recommendation is withheld, `tested_plan` retains that observation. The default budget is 200 adapter invocations.

`verify` directly runs an explicit order and marks it `policy: excluded` when it falls outside the declared precedence rules. A diagnostic replay can pass even when policy excludes the order. `gate` returns exit 2 with reason `policy_excluded` before launching the adapter in that case. A manifest can use constraint planning or deterministic prefix pruning. Verdicts apply to the tested inputs, selected versions, and declared policy. A verified order has its own native run. The live spool verifies process-crash recovery and same-ID retry on the QNX guest. Its timing describes the test guest.

Run `python3 tests/test-planner.py` with a host C compiler and `python3 tests/test-evidence.py`. The regressions exercise hidden passing and failing orders, explicit replay outside policy, budget exhaustion, and changes that contradict the committed evidence.

## License

Rollout Proof is released under the [MIT license](LICENSE). A fresh native run uses your licensed QNX SDP.
