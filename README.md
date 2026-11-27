# Rollout Proof for QNX

Rollout Proof rehearses process upgrades and rollbacks on QNX OS 8.0. It tries possible orders in isolated trials, checks what the workload actually did after each replacement, and reports a verified order, a block, or inconclusive evidence. It runs supplied workloads in a local guest and recommends a plan for the declared requirements.

## Build and run in QEMU

Use a licensed QNX SDP 8.0 installation on an x86-64 Linux build host. The QEMU runner needs `qemu-system-x86_64`, Perl, and Python 3.

```sh
. "$HOME/qnx800/qnxsdp-env.sh"
bash build-image.sh
bash run-image.sh build/qemu/output
python3 verify-report.py build/qemu/output/evidence.log --html rollout-report.html
```

When QEMU runs on a separate host, copy all three image files (`ifs.bin`, `disk-qemu`, and `disk-qemu.vmdk`) together to that host and point `run-image.sh` at their directory. Set `ROLLOUT_QEMU` to the emulator path if it is outside `PATH`. The source package requires your own licensed SDK and target build.

The QNX boot runs both plans and explicitly replays the spooler rollback attempt with the same `rollout-proof` binary. The report verifier checks the observed lane and record data as well as the checker decisions and exit codes.

The runner reserves the image directory while its QEMU session is active. A failed or interrupted run leaves the last complete evidence log available. Check the runner exit status before treating a log as a new result.

## Run an individual rehearsal

In a QNX guest with the binaries and workload manifests installed, run:

```sh
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/parcel.conf
/system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/spooler.conf
/system/rollout-proof/bin/rollout-proof verify /system/rollout-proof/workloads/spooler.conf rollback writer reader indexer
```

`plan` evaluates upgrade and rollback permutations. `verify` replays a single order. Exit 0 means all requested directions have a verified plan, exit 2 means a requested direction is blocked, and exit 3 means observations were inconclusive. Exit 1 indicates invalid usage or setup.

## What the workloads prove

| Workload | Observation | Expected decision |
| --- | --- | --- |
| Parcel routing | Old and new router binaries exchange native QNX IPC with a scanner process. A downstream pipe records the actual simulated destination separately from the router's IPC reply. | Upgrade scanner first. Roll back router first. Router-first upgrade loses a dispatch. |
| Log spooler | Versioned writers append records. Readers decode them, while a separate indexer builds an on-disk ID-to-offset index. The observer checks actual index offsets against the records they locate. | Upgrade the reader and indexer in either order, then the writer. Rule out all six rollback orders after a format-2 record is retained. |

The spooler resets its scratch state between candidate orders and retains it between steps of each order. For the writer-first rollback, the old writer appends format 1 and all records remain readable. Replacing the reader with v1 then fails on retained record 1, still in format 2. The index remains valid at that step. During upgrade, updating the writer while only the reader has been upgraded fails independently on the old indexer, even though the reader still reads the new record.

## Declare a workload

A manifest names a local adapter, two to four components, and the observable counts that must match at each step. The spooler requires each retained record to be readable and indexed to the correct offset. The manifest contains no compatibility table or preferred order.

The checker invokes a fresh adapter for each candidate with `upgrade` or `rollback` and the component names in the candidate order. The adapter must start the relevant endpoint, change one component per boundary, and emit `STEP METRIC VALUE` lines to stdout. Step 0 is the healthy baseline for that candidate. Each later step follows the replacement of one component. An observed violation after a healthy baseline is enough to block the order. The checker reports an inconclusive trial when missing or malformed observations prevent a decision.

`prune deterministic-prefixes` opts in to skipping orders whose exact ordered prefix already failed a measured requirement in another trial in the same direction. Use it for adapters that reproduce their starting state, inputs, and per-step effects for the same prefix, independently of the later components in the order. The report records the skipped order, failed prefix, and actual observation that supports the decision. Inconclusive trials supply no pruning evidence. `verify` runs the requested order directly.

This prototype rehearses two versions per component and uses deterministic simulated inputs. The resulting plans are specific to the tested workloads, versions, and requirements.

## Inspect the committed QNX run

The [captured QNX 8.0.0 run](evidence/qnx-8.0.0.txt) includes both workloads and the explicit rollback replay. Check the recorded observations and render the local HTML report without a QNX SDK:

```sh
python3 verify-report.py evidence/qnx-8.0.0.txt --html rollout-report.html
```
