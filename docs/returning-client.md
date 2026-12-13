# Will an offline worker get the right setting on reconnect?

Use this gate when one known MQTT client must resume an existing subscription and can act on the first setting it receives. It checks a disposable rollback plan. It does not migrate a database, reconnect a fleet or run the worker's application.

**Scope check.** Only use this comparison if the operator has established that earlier values on one exact topic are superseded. A printer destination can be such a setting. A print job, a payment, a command or a transition log is not. If a worker needs both B and C, sending only C loses data. Do not use this policy for that worker. The tool cannot infer the business meaning of a topic.

## If the backup already has a setting waiting

A worker can be offline **before** the backup. Replaying only the final route does not replace a message already waiting in that worker's durable queue. Compare these two recordings with the same requested plan, source contract, logical baseline and acknowledged journal. The destination backups are intentionally different.

| What the isolated backup probe received | Full session replay | Session plus latest | Logical settings only |
| --- | --- | --- | --- |
| Nothing queued, session present | B then C, hold | C, qualified | Session lost, hold |
| One earlier A queued, session present | A then B then C, hold | A then C, hold | Session lost, hold |

Every plan finished with all four retained requirements met. The worker requires C immediately. Nothing qualifies in the second run. This is a reason to **hold that recovery**, not permission to erase the queue, reset the client ID or discard work.

Run the following checks independently. Add `--json` to inspect the probe, restored backup hashes and ordered deliveries. They verify the recordings offline, not a connected system.

```sh
python3 rollback.py check-gate --plan session-latest --record evidence/return/empty \
  --receipt 4b4133fbb5743a2769cee2532f91590cd2a13d50d34e67af5d63a25e1a482379
# Expected exit 0 for the witnessed empty queue.

python3 rollback.py check-gate --plan session-latest --record evidence/return/pending-seed \
  --receipt caf3b850739410758c9d8149980ab5fda1f400caeaf8486addc3e9ea190fb263
# Expected exit 2 for the witnessed pending route.
```

For fresh trials use the publisher, trusted private lab and approvals below, substituting one of these `--returning` policies per run. Use `--plan session-latest` and a new `--out` directory each time.

* [empty](../examples/publisher/receipt.empty.json): no prior setting should be waiting.
* [pending-seed](../examples/publisher/receipt.pending-seed.json): the lab sends one copy of the existing seed on the chosen topic after the subscriber goes offline, **before** the stopped backup. It must have an existing seed. This is a controlled setup message, not an extra write in the later journal. Only the selected topic's subsequent writes can be reduced.

These are explicit `qnx-return/2` policies with `queue_at_backup`. The original `qnx-return/1` rehearsal below checks an empty queue at enrollment only. The two new policies verify the initial condition independently: a separate copy of the stopped backup must match the starting retained state, resume the same ID without subscribing again and deliver exactly the declared queue. That probe copy is discarded. Both session plans then restore an untouched copy of the same backup, checked by SHA256. The logical control never restores the session. A different plan, policy or receipt cannot be substituted for the approved run.

The lab allows at most 16 deliveries on the selected topic, counting any queued seed. Missing or contradictory observations stop the run (exit 3). This is not a scanner for a real backup. If the actual queue is unknown, a passing empty rehearsal does not clear the worker. Other queue shapes, commands and multiple clients remain outside the contract.

## Reproduce the decision without QNX

From the repository root, run these independently with Python 3.10+. The second command is expected to exit 2.

```sh
python3 rollback.py example receipt --plan backup-journal
python3 rollback.py check-gate --plan session-journal --record evidence/return/receipt \
  --receipt 08b21b424c6c631414911365dcd717827feff660bc65c57566ee7137fb01d4ec
```

The first recording qualifies a logical restore for fresh subscribers. The second, separate rehearsal uses the same [ordinary Paho publisher](../examples/publisher/receipt-app.py) and [retained requirements](../examples/publisher/receipt.requirements.json) but adds a [returning client requirement](../examples/publisher/receipt.returning.json) and tests the subscription on the destination. Within that second rehearsal, both session plans restore the **same** stopped backup. Add `--json` to see their matching `baseline_sha256`, fresh state scores, ordered deliveries, different process IDs and individual errors. A score of 4/4 counts **only retained settings**. Use the exit status and `qualified` field for the requested plan.

| Check | Session plus journal | Session plus last route | Settings only, last route |
| --- | --- | --- | --- |
| Final route for a new subscriber | C | C | C |
| Language unchanged, translation present, retired banner absent | Yes | Yes | Yes |
| Same offline subscription resumed | Yes | Yes | No |
| First delivery on return | B, then C follows | C | None |
| Result for a worker needing C immediately | Hold | Qualified | Hold |

A live subscriber watching the replay can also spot the B to C transition. It cannot tell whether **another** subscriber's session survived. A manual client that reconnects with the same durable ID and checks the session flag and deliveries can do this. The gate makes that comparison repeatable against identical inputs and retains the exchanges.

## Run a fresh lab trial

1. Follow the [QNX SDP 8.0 build and host setup](observed-publisher.md#1-build-a-disposable-target) and prepare the [Paho 2.1.0 wheel](observed-publisher.md#2-test-one-requested-plan). Use only approved private guest images and synthetic inputs. This runs trusted Python on the host, **not in a sandbox**. Review the app before running it.
2. Keep the supplied retained requirements, then review `examples/publisher/receipt.returning.json`. That second policy names a distinct worker, its one exact setting, and the first allowed value. To test another workload, follow the [publisher guide](observed-publisher.md) and change the two policies, source profile and app together. The returning policy must use the same gateway, release, base and tip as the retained policy, with a different client ID from the publisher. Use 1 to 23 alphanumeric characters for that ID. `first` must match the required final nonempty value. The observed journal must contain at least one write and **no deletion on this chosen topic**. A deletion on a different topic is preserved.
3. Request exactly one plan. Use a new output directory each time.

```sh
python3 rollback.py gate --publisher build/current/receipt.publisher.json \
  --requirements examples/publisher/receipt.requirements.json \
  --returning examples/publisher/receipt.returning.json \
  --app examples/publisher/receipt-app.py --plan session-journal --out build/worker-full
```

Check the plan, topics and approved hashes, then type `START`. Review the changes actually acknowledged by the source and the frozen contract, then type `REHEARSE`. Save the printed gate receipt digest separately. The destination compares all three strategies. Only the requested one controls the exit code.

* `session-journal`: restore the backed up session and replay all writes. Here the worker receives head B before head C. **HOLD (2)** even though the final state and another plan pass.
* `session-latest`: restore the same session and omit only superseded writes to the explicitly approved topic. Keep all other operations, including deletes, in their original order. Rerun with this plan and `--out build/worker-last` to qualify this example in rehearsal **(0)**. This is not deployment approval.
* `logical-latest`: reconstruct just the logical seed from scratch and apply the same reduced writes. The broker explicitly reports a new session. **HOLD (2)** because the worker requires the original subscription.
* **STOP (3)**: unsupported policy, incomplete observation or inconsistent evidence. A resumed session with no delivery is not evidence that the correct value arrived. Resolve the missing evidence before trying again.

Recheck either result offline using its original receipt and exact requested plan:

```sh
python3 rollback.py check-gate --plan session-journal --record build/worker-full \
  --receipt "${RECEIPT:?Use the gate digest saved outside the directory}"
```

The [repeat lock](observed-publisher.md) also binds the returning policy and requested plan. Never substitute a different plan with the same lock. Regenerating a digest from changed files does not establish trust.

## What the guest actually proves

* The [publisher capture](../evidence/return/receipt/export/source/serial.jsonl) uses Mosquitto 2.1.4 on QNX 8.0.0 x86pc in QEMU. The [destination transcript](../evidence/return/receipt/trial/serial.jsonl) uses the pinned 2.0.23 binary on a separate QNX guest with no network interface other than loopback. The native process, its persistence file, restart and TCP replies matter here. A host model of the stream is not a substitute. This is normal [MQTT 3.1.1](https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/os/mqtt-v3.1.1-os.html) behavior (sections 3.1.2.4, 3.2.2.2 and 3.3.1), not a QNX defect or a database format incompatibility.
* The destination builds a synthetic baseline. It enrolls one durable subscriber with Clean Session off and a QoS 1 subscription. It verifies enrollment with an empty resumed queue. Only the pending-seed condition then queues one copy of the seed before stopping the broker. **No source session or production database is imported.** The worker stays offline throughout replay. The two session plans compare the restored backup's SHA256 before applying changes. The third control deliberately omits the subscription.
* Each plan stops and restarts the broker, verifies fresh retained observations against the independent requirements, then reconnects the same ID **without subscribing again**. The [client probe](../recovery/returning.py) checks CONNACK, Session Present and actual QoS 1 deliveries in order. Each exchange requires a PINGRESP and a clean end to the bounded guest exchange. The bridge uses separate connections: it acknowledges the IDs just observed when resuming, verifies their exact duplicate frames, then confirms the resumed queue is empty. Those protocol retries are not counted as additional updates. Unexpected flags, counts or sequences stop the check.
* This covers one exact subscription and the bounded delivery window, not arbitrary clients, permanent delivery, exactly once execution, device behavior or recovery of other queued traffic. The broker intentionally receives synthetic writes. No physical printing, field adoption or general rollback guarantee is established. A saved digest detects changes to the supplied recordings; it does not authenticate their author.
