# Rollout Proof for QNX

**The broker has the right setting. What does the offline worker receive first?**

A printer route moved from A to B, then C. After a rollback, a new subscriber sees C. But a worker that reconnects to its old subscription can receive B first. If it acts on the first message, checking the broker's final state is not enough.

Rollout Proof helps QNX release engineers rehearse a recovery before reconnecting clients. Its native C checker is built with `qcc` for QNX 8; the Python host tools run lab rehearsals and recheck their evidence. It never deploys.

## Start here: run a check from this checkout

| If you want to… | Start here |
| --- | --- |
| Reproduce the exact result shown in the demo | [Verify CatalogLab](#verify-cataloglab), offline after download |
| Try a bundled pass, hold and stop on this checkout | [Run the first hour controls](#run-the-first-hour-controls), no download or SDK |
| Inspect or rerun the QNX C workloads | [Verify the recorded suite](#verify-the-earlier-native-suite) or [build and boot it](#build-and-run-the-earlier-native-suite-in-qemu) with QNX SDP 8.0 |

### Verify CatalogLab

Use a macOS or Linux terminal with Python 3.10+, Git, curl and shasum. Copy the whole block. It downloads the five [release assets](https://github.com/dolepee/rollout-proof/releases/tag/dual-queue-evidence-v1), checks their contents and runs the verifier in a new temporary folder without changing your checkout.

~~~sh
(
  set -eu
  lab="$(mktemp -d "${TMPDIR:-/tmp}/rollout-cataloglab.XXXXXXXX")"
  cd "$lab"
  release=https://github.com/dolepee/rollout-proof/releases/download/dual-queue-evidence-v1
  for asset in cataloglab-dual-queue-evidence.zip cataloglab-dual-queue-pins.json \
      verify-dual-queue.py CATALOGLAB-VERIFY.md CATALOGLAB-SHA256SUMS.txt; do
    curl -fsSL --retry 2 "$release/$asset" -o "$asset"
  done
  shasum -a 256 -c CATALOGLAB-SHA256SUMS.txt
  git clone --quiet -c advice.detachedHead=false --depth 1 --branch dual-queue-evidence-v1 \
    https://github.com/dolepee/rollout-proof.git rollout-proof
  python3 -BS verify-dual-queue.py --checkout ./rollout-proof
  printf 'Verifier files: %s\n' "$lab"
)
~~~

The final verifier command is offline. It requires the clean commit and tree pinned by the release guide (`aba4efc`), not current `main`. It does not start QNX or either application.

| Output to look for | What happened in the lab |
| --- | --- |
| **trial-a: 2** | Full replay held. The original station received a stale setting first; the auditor received all four entries. |
| **trial-b: 2** | Compact replay held. The same stale setting arrived first, and the auditor missed one entry. |
| **trial-c: 0** | A separately approved unused station received only the current setting; the original auditor received all four entries. This qualifies only that broker delivery. |
| **app-1: 0 / app-2: 2** | With an existing row plus four incoming entries, the first synthetic ledger reopened with five; the second reopened with four and held. |

All three broker trials met the same four retained-state checks: three values and one required absence. The wrong plan, wrong pin and mixed receipts each stop with exit 3. The outer verifier exits 0 if all expected outcomes reproduce. It does not clear either original-station plan or authorize deployment.

<details>
<summary>See the real CatalogLab terminal output</summary>

![The pinned CatalogLab verifier reports trial exits 2, 2 and 0, application exits 0 and 2, and three negative controls exiting 3](docs/images/cataloglab-host-verifier.png)

The left side is an actual offline host terminal run. The reading key on the right is explanatory, not part of the CLI.

</details>

### What ran where

- **CatalogLab:** Isolated QNX 8.0.0 x86-64 guests ran Mosquitto and recorded the broker exchanges. A host Python verifier rechecks the saved exchanges; separate synthetic host readbacks check what each app saved. Hashes bind the artifacts to the published packet, not to an external attestation.
- **Native QNX checker:** In a separate [QNX run recorded on 28 November 2026](evidence/qnx-8.0.0-clean-checkout.txt#L105-L113), upgrading the worker first ended healthy. At the intermediate step the old watchdog ignored 16 of 18 heartbeats, restarted the worker and completed zero units. Upgrading the watchdog first completed a unit at every step. The [watchdog uses QNX timer pulses](src/heartbeat.c#L18-L30); the parcel example uses [native message passing](src/parcel_router.c#L16-L45). The checker is built with [qcc](build-qnx.sh#L5-L12) and [mkqnximage](build-image.sh#L128-L137) for QNX 8.0.0 in x86-64 QEMU. CatalogLab and the current host checks do not run that checker in a new guest.

### Run the first hour controls

From a complete checkout and Python 3.10+, run these separately. This is the bundled retired-setting exercise, not CatalogLab. No SDK, guest, network or install is needed.

~~~sh
python3 -BS tools/rollout-proof-setup.py doctor
python3 -BS tools/rollout-proof-setup.py start --case pass  # exit 0
python3 -BS tools/rollout-proof-setup.py start --case hold  # exit 2
python3 -BS tools/rollout-proof-setup.py start --case stop  # exit 3
~~~

HOLD is a measured failure. STOP uses a deliberately invalid pin. For a command that runs from another directory, [install the optional host launcher](docs/first-hour.md#optional-install-the-local-host-command).

**Direct evidence commands** are still available:

```sh
python3 rollback.py example receipt --plan backup-positive  # HOLD, exit 2: the retired banner returned
python3 examples/shared/readbacks.py                       # exit 0: all three expected decisions reproduced
```

The first command rechecks recorded QNX deliveries. The second rechecks separate synthetic host readbacks, including two expected holds. Neither starts a guest or an application.

**Additional recorded evidence:** [Verify the RepairEast pending-audit bundle](https://github.com/dolepee/rollout-proof/releases/tag/pending-audit-evidence-v1) with its own pinned checkout `fb8d54cca87c21e31e094dd8cbcd73a035eccebe`, not current `main` or CatalogLab. It pairs recorded QNX deliveries with separate host replay.

The host CLI returns **0** for success, **2** for a measured HOLD and **3** when it cannot make a trustworthy decision. An invalid invocation also exits 3, with a separate message on stderr or a structured STOP on stdout with `--json`. The native checker has [its own arguments and exit codes](docs/using-rollout-proof.md).

The [first hour guide](docs/first-hour.md) shows how to adapt a manifest and try an app readback. To run the same offline tests as GitHub Actions, run `python3 -BS tools/rollout-proof-setup.py doctor --developer` and `python3 -BS scripts/run-host-tests.py`. They do not build or boot QNX.

## Check the returning worker

Recompute this [recorded rehearsal](evidence/return/receipt/gate.json) from both guest transcripts. Use Python 3.10+ from the repository root. No network, SDK or VM is needed.

```sh
python3 rollback.py check-gate --record evidence/return/receipt --plan session-journal \
  --receipt 08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec
```

Expect **HOLD, exit 2**. This operator says the printer route is a replaceable setting. The same worker must resume and receive only C. The requested plan is blocked even though a different one qualifies.

| Recovery tested after broker restart | Fresh state | Same client, no new subscription | Result |
| --- | --- | --- | --- |
| Restore session and replay every change | 4/4 | B, then C | Hold: B is obsolete |
| Restore session and replay only the final route, keeping other changes | 4/4 | C | Qualified in this lab |
| Restore only logical settings with that same final route | 4/4 | Session lost, no message | Hold: subscription lost |

[Run a returning client check with your own publisher and requirements](docs/returning-client.md). The worker is a synthetic MQTT subscriber, not an actual printer. The comparison uses real broker replies. It is **not** safe to discard intermediate events, commands or transitions. Use the original retained state gate below if clients always subscribe afresh.

**What if A was already waiting in the backup?** The same last-route recovery still scores 4/4, but the worker gets A before C. All three plans fail this client contract. [Compare the empty and pending queues](docs/returning-client.md#if-the-backup-already-has-a-setting-waiting) against the same publisher journal. Each recording checks a disposable copy before testing untouched restores. A passing empty rehearsal does not qualify an unknown queue.

**Did the application save the right state?** A station can receive C correctly and still use the wrong language from its local file. [Compare the same QNX recording against two application caches](docs/application-readback.md) or bring your own read-only file check. Application replay runs separately on the host. It cannot override a broker failure.

**Can the workers hand over one role?** Both counters finish with the right setting, but if B reconnects first, both briefly advertise Express. [Check both orders from the same QNX checkpoint](docs/handoff.md) against an operator rule allowing at most one active worker. The application files are observed on the host after each saved update, not continuously.

**Does the same topic also feed an audit log?** A plan that protects a returning station can still lose the auditor’s transition history. [Check both obligations on one backup](docs/shared-topic.md) before qualifying a plan. Replacing the station is a separate option only if the old session can stay disconnected. The [stopped QNX lab checkpoint path](docs/stopped-checkpoint.md) checks whether work already waiting in the original session changes the decision.

A qualifying broker receipt does not certify what either application saved or used. Replay one qualified app outcome and two holds from a clean checkout with `python3 examples/shared/readbacks.py`. [Bind two app-owner readbacks to that exact plan](docs/shared-app.md) when the release depends on both effects. For a closed file or SQLite ledger, [use the built-in reader without writing an adapter](docs/shared-app.md#use-a-built-in-reader-no-observer-code-needed). For a supported local CLI, [prepare and approve one rehearsal job](docs/shared-app.md#rehearse-a-supported-app-with-one-job-file). To [check both effects from an owned stopped lab backup](docs/stopped-checkpoint.md#check-both-apps-after-the-owned-backup), replay the exact qualified broker receipt into separate trusted host applications.
If both durable clients already had a known queue, [test an owned backup with both queues](docs/stopped-checkpoint.md#check-an-owned-backup-with-two-known-pending-queues). A separately approved fresh station is a lab-only alternative, not a substitute for the requested plan.

## Check retained settings for new subscribers

A standard Eclipse Paho client sent four retained writes to Mosquitto **2.1.4** on QNX 8. Among them was a deletion. When a second QNX guest running **2.0.23** restored the baseline and replayed only positive writes, the retired banner came back. Replaying the complete acknowledged journal met all four requirements after restart.

Run these independently with Python 3.10+. They recheck the raw source and destination recordings without network access, an SDK or a guest. They do not boot QNX or deploy anything.

```sh
python3 rollback.py example receipt --plan backup-positive   # HOLD, exit 2
python3 rollback.py example receipt                          # backup-journal, exit 0
```

**Test your own requested plan.** [Prepare a private QNX lab](docs/observed-publisher.md#1-build-a-disposable-target), then [run the release gate](docs/observed-publisher.md#2-test-one-requested-plan) in one terminal. Once the lab and Paho wheel are ready:

```sh
python3 rollback.py gate --publisher build/current/receipt.publisher.json \
  --requirements examples/publisher/receipt.requirements.json \
  --app examples/publisher/receipt-app.py --plan backup-positive --out build/positive
```

Before starting a guest, [prepare and verify the pinned Paho wheel on the host](docs/observed-publisher.md#2-test-one-requested-plan) at `build/paho.whl` (or `<lab>/paho.whl` with `--lab <lab>`). The offline checks above do not need it. Review the local Python application before running it. Approve the inputs, then review the observed writes before the second boot. The requested plan stays on **HOLD** even when a different plan passes. A teammate can recheck both recordings offline with `check-gate` and one independently saved receipt.

The operator supplies a logical seed and separate acceptance requirements, **not a script of expected writes**. A local adapter checks actual broker replies on guest loopback before acknowledging the publisher. This is a constrained, single writer test using synthetic settings and a fresh clean connection per write. It does not establish a format incompatibility between these releases.

## Prefer a scripted workload?

A ticket desk's last publisher change moved printing to unit 6. An earlier change removed its spring banner. Restoring a backup and reapplying only positive writes brings that banner back. The following commands reconstruct the decision from two separate QNX sessions, including the source acknowledgements. Use Python 3.10+ from this checkout. No SDK, network or additional packages are needed for replay.

```sh
python3 rollback.py example desk --plan backup-positive   # HOLD, exit 2
python3 rollback.py example desk                          # backup-journal, exit 0
```

[Run the lab publisher, check compatibility and rehearse its actual export](docs/capture-publisher.md). Supply ordinary JSON settings and a separate release requirement. New publisher and import runs support exact topic names up to 96 ASCII bytes and printable UTF-8 settings up to 512 bytes. No custom client, wire encoding or serial extraction is needed. This is a synthetic, single writer MQTT lab, not a data collector for production brokers. The guest boot and Mosquitto interfaces are deliberately narrow.

## Already have an application export?

Give the operator command a logical MQTT baseline, an ordered journal of actual publisher acknowledgements, the settings the application must see after rollback, and the profile of a compatible disposable QNX guest. No source edits required. The operator checks the release contract independently of the application export.

[How to import your own evidence and rehearse it on QNX](docs/imported-release.md). The small import adapter supports a defined retained MQTT subset, not general databases or arbitrary QNX installations.

### What happens when the requirements change?

The packing label example uses an actual subscriber export and three acknowledged changes captured on an independent QNX session with synthetic data. Another guest snapshot tested each plan **after restarting** the destination broker. Run these checks separately with Python 3.10+ from the project root. No licence or network is required to read the recordings.

```sh
python3 rollback.py example packing --plan backup-positive   # exit 2: deleted setting returned
python3 rollback.py example packing                          # exit 0: full journal, 4/4
python3 rollback.py example packing-hold                     # exit 2: no qualifying plan
```

The last recording uses the **same baseline and journal**. Only the operator's requirement changes. It asks for `compact`, but the last acknowledged style was `bold`. Even the best recovery returns 3/4. No plan qualifies. Missing or stale evidence is a different result: stop with exit 3.

All examples are isolated release rehearsals, not deployments. The historical broker versions in the earlier recordings must not be put into service. This repository contains no broker or QNX image binaries.

## Two additional workload controls

```sh
python3 rollback.py example line --plan backup-positive  # HOLD, exit 2
python3 rollback.py example line                         # backup-journal, exit 0
python3 rollback.py example field                        # inventory, exit 0
```

| Finishing line recovery | Requirements met | What the fresh subscriber saw |
| --- | ---: | --- |
| Restore the backup | 1/4 | Wrong line, deleted setting back, new setting missing |
| Replay only the changes onto an empty broker | 3/4 | Lost the unchanged setting |
| Restore and apply only positive writes | 3/4 | Deleted setting came back |
| Restore and replay the complete acknowledged journal | 4/4 | All four requirements met after restart |

The field reader has a complete current inventory. An empty broker loaded from that simpler source meets 5/5, as does backup plus the full journal. A missing, stale or inconsistent receipt stops the check with exit 3. These are **synthetic release rehearsals**, not permission to deploy. Missing values are bounded observations with a positive control, not a permanent guarantee.

[Rehearse a new contract on QNX, inspect the evidence and understand the limits](docs/mandatory-rollback.md). The historical broker pair demonstrates a real persistence format boundary. **Do not deploy these obsolete versions.**

## Earlier question: may the updated service stay?

The separate [two-message codelab](examples/mqtt/README.md) allows the newer broker to restart. That is different from the mandatory return above. Run the original comparison without a QNX licence:

```sh
python3 verify-recovery-choices.py
```

The in-place downgrade recovered **0/2** retained messages; the pre-upgrade backup started but recovered **1/2**; restarting the newer broker on the existing checkpoint recovered **2/2**. The tool verifies the original suite **and** a separate backup comparison; it does not run a new QNX guest. See [which evidence it checked](docs/recovery-choices.md).

## Point it at your own components

A separate [stock-host checkpoint preflight](docs/host-preflight.md) can veto an incompatible
application backup before spending time on a QNX rehearsal. It does not approve rollback or deployment.
The public guide and tests describe the eKuiper preflight contract; the actual stock Linux
capture is not included in the public evidence for offline replay.

[Using Rollout Proof on your release](docs/using-rollout-proof.md) documents the
manifest directives, the adapter contract (`<adapter> upgrade|rollback
<component>...`, observations printed as `step metric value`), and the exit
codes (`0` verified, `2` blocked, `3` inconclusive). Start from
`workloads/mqtt.conf` and swap the adapter.

## Verify the earlier native suite

This command checks the native suite and newer broker restart, not the backup comparison or the new withdrawal evidence. The [clean-checkout capture](evidence/qnx-8.0.0-clean-checkout.txt) records the full suite on QNX OS 8.0.0 in x86-64 QEMU, including both native Mosquitto gate decisions. A separate [recovery capture](evidence/qnx-8.0.0-mqtt-recovery.txt) shows both retained messages coming back after the old broker rejected rollback and 1.5.6 restarted on the same database.

```sh
python3 verify-report.py evidence/qnx-8.0.0-clean-checkout.txt --require-mqtt --require-provenance \
    --mqtt-recovery evidence/qnx-8.0.0-mqtt-recovery.txt --html rollout-report.html
```

This command checks the older capture, both recorded MQTT gate receipts, and the recorded broker recovery. Open `rollout-report.html` in a browser; the standalone report needs no external resources. The committed suite was recorded on November 28, 2026 from `1d21f403c345d2685f3175c2a8f55a128d0a7734`. The capture's `src/` and `workloads/` files matched the reviewed native core at `0e87e623`. Later adapter setup diagnostics are not part of the recorded build. The verifier checks the recorded checker digest and workload manifest digests, not whether the recording came from this checkout. Matching source files do not establish a fresh boot or the identity of a newly built binary. The Mosquitto codelab shows how to rebuild the guests and replay the results. [Mosquitto codelab](examples/mqtt/README.md)

- **Mosquitto.** Both tested upgrades preserved the retained message. Mosquitto 1.5.5 rejected the format-4 database written by 1.5.6, so both rollback orders were blocked. Restarting 1.5.6 recovered the retained messages accepted before and after the upgrade from the same database.
- **Live recovery.** The old writer accepted record 5. After the format change, the old reader rejected record 6. The same client recovered all eight IDs after a writer crash. The broken retry duplicated record 7.
- **Watchdog.** The v1 watchdog restarted a v2 worker before it completed a unit. Watchdog-first upgrade and worker-first rollback both passed.
- **Planner coverage.** Per direction, 84 of the 6,720 policy-eligible orders ran on QNX, including 68 swap audits. The remaining 6,636 orders were unexecuted. The upgrade order passed its own trial. Rollback was inconclusive because eligible orders were left untested. A false independence declaration produced two counterexamples and the checker withheld a recommendation.

<details>
<summary>See the generated report for the recorded QNX watchdog workload</summary>

![The standalone report shows that upgrading the worker first blocked on units processed, while watchdog first verified](docs/images/watchdog-report-excerpt.png)

This is the standalone report generated from the earlier native suite, not the CatalogLab visualization or a new guest run.

</details>

## Build and run the earlier native suite in QEMU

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

For CI or a release check, run `rollout-proof gate MANIFEST upgrade|rollback [COMPONENT...]` on QNX. Supply the proposed order to enforce its precedence rules and rehearse it once. Omit the order to search for a passing plan in the selected direction. Exit 0 qualifies only the reported tested order in that direction, not a deployment. Exit 2 blocks the requested direction or order. Exit 3 means the result is inconclusive, and exit 1 indicates invalid usage or setup. Keep the gate output with the tested artifacts and configuration.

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
