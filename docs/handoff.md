# Can the two workers hand over one role?

Two independent counter signs remember their last setting while disconnected. Only one should advertise Express. A is still advertising it. A withdrawal is waiting in A's offline queue. B has nothing waiting. The publisher refreshes A as Standard, then assigns Express to B. After rollback both broker settings are correct. So are both **final** files.

The difference is **when** each file changes:

| Serial order | Start | First saved change | After both workers finish | Result |
| --- | --- | --- | --- | --- |
| A then B | A | Neither | B | Pass for this order |
| B then A | A | **A and B** | B | Hold |

A temporary gap is allowed. An overlap is not. The operator must be able to keep B waiting until A's withdrawal is **saved and verified**. Starting A first is not enough. This tool tests the ordering; it cannot enforce it.

## Check the recordings offline

From the checkout with Python 3.10+. These commands only read evidence. No QNX image, application, SDK or network is needed.

```sh
gate=2a85156cd01fd2da9aaa9f12d9e1d084b3413bf84d327b0f246d8779d039d76b
python3 rollback.py check-handoff --record evidence/handoff/gate --receipt "$gate" \
  --plan session-latest --order both --trial evidence/handoff/both \
  --run b7f01c7179e7ac0870d7831843bb4a8f72d9336cb5ea1a8ab860a97f69313801 \
  --result 95b2fbb4a022229596accd749be30c0c3e09ecb444b9bc933fd6807dde1c81c6
# HOLD (2): the two serial orders must both pass. B going first breaks the rule.
```

If your operator procedure can guarantee A completes its updates before B starts, use a separate approval. Changing the requested order on the first recording stops with exit 3.

```sh
gate=2a85156cd01fd2da9aaa9f12d9e1d084b3413bf84d327b0f246d8779d039d76b
python3 rollback.py check-handoff --record evidence/handoff/gate --receipt "$gate" \
  --plan session-latest --order A-then-B --trial evidence/handoff/A-then-B \
  --run 599e8c28953be3ae5d2581ee04ee49b25aa43a1c604bdf207a514de8bea2ced6 \
  --result ba6cc3dc79ae21a4294a938e7c418c69d675e38cae318e10b4d3e3529703df8f
# QUALIFIED IN REHEARSAL (0): A then B only. The opposite order still holds.
```

Use `--json` for the backup and checkpoint hashes, initial queue probes, deliveries, roles at each boundary and reasons. Step 0 is the initial pair, followed by every logical update, then a final reopen. A repeated Standard setting counts as another read, even though the role stays unchanged.

## Make a fresh recording

Use private synthetic state only. A trial records the MQTT values, program fingerprints and both file readbacks. The bundled [publisher](../examples/handoff/post.py) and [driver](../examples/publisher/station-handoff.py) are ordinary trusted host Python, **not sandboxed**. Read them before launching. Do not run a driver received in evidence.

1. Choose a verified [returning client gate](returning-client.md) for worker A, with an explicit `qnx-return/2` queue condition and a session plan. The bundled gate is sufficient for the example. A fresh joint capture needs the matching [approved destination image](observed-publisher.md#qemu-host-setup) under `build/destination-guest`. You do not need to boot the source again. To recreate the example from scratch, first run `rollback.py gate` with the matching lab, [writer](../examples/handoff/writer.json), [requirements](../examples/handoff/target.json), [A policy](../examples/handoff/A.json), publisher and `--plan session-latest`. Keep the new **gate directory and digest together** throughout the steps below.

2. Review the [joint rule](../examples/handoff/policy.json). It binds the gateway, release and revision window. A must exactly match the source gate's original client declaration. B needs a different durable client ID and a different exact topic in the same release. Both topics must be replaceable settings with a nonempty retained target and at least one update, no deletion, and at most 16 logical deliveries per worker. `session-latest` reduces writes only for A. B receives its entire stream. Do not use this for transactions, commands or event logs.

   For each worker give the exact UTF-8 bytes (including any newline) of two distinct, bounded readbacks, `active` and `inactive`, plus the approved `before` and `target` labels. Only these two outputs are recognized. Use separate, stable files and one deterministic application, checker and version for the pair. The example reads route and language, not a value chosen by the checker from the target.

```sh
gate=2a85156cd01fd2da9aaa9f12d9e1d084b3413bf84d327b0f246d8779d039d76b
record=evidence/handoff/gate
app=examples/publisher/station-check.py
driver=examples/publisher/station-handoff.py
inputs=examples/handoff
trial=build/my-handoff
python3 rollback.py handoff-plan --record "$record" --receipt "$gate" \
  --plan session-latest --order both --version station.1 \
  --application "$app" --check "$app" --driver "$driver" \
  --cache-a "$inputs/A.ini" --cache-b "$inputs/B.ini" \
  --policy "$inputs/policy.json" --out "$trial"
```

3. Compare the printed request with your own release approval and file hashes. Save its Run SHA256 separately as `RUN`. Only now launch your trusted local driver in the same shell. It checks the pins and runs a fresh destination guest, not a production broker.

```sh
PYTHONPATH=. python3 -BS "$driver" --trial "$trial" --run "$RUN" \
  --record "$record" --image build/destination-guest \
  --cache-a "$inputs/A.ini" --cache-b "$inputs/B.ini"
```

4. Save the Result SHA256 separately as `RESULT`. Do not calculate replacement digests from the files under review. Recheck with the original approval.

```sh
python3 rollback.py check-handoff --record "$record" --receipt "$gate" \
  --plan session-latest --order both --trial "$trial" --run "$RUN" --result "$RESULT"
```

* **0** means the requested serial order(s) met the rule at every observed boundary. Both orders are always recorded. `--order both` requires both. To request `A-then-B` or `B-then-A`, start over with a new directory and pin that order in the preparation and verification steps.
* **2** means complete observations showed a failure, including simultaneous active roles, wrong delivery, wrong saved state or a failed underlying gate.
* **3** means the decision is unavailable. Examples include missing or inconsistent evidence, unknown application output, wrong initial file, missing session or changed approval. A failed driver leaves no usable result. Never reuse an attempted directory.

For your own [file adapter](application-readback.md#connect-an-existing-read-only-check), call `recovery.handoff.observe` with the paths and callbacks in the example driver. The callbacks receive only a private state path and, on update, the delivered bytes. Use one closed regular file per worker up to 1 MiB, a synchronous commit, no sidecars or background writers, and a read-only check returning 1 to 4096 bytes. The driver is responsible for timeouts and truthful use of the declared artifacts.

## What this does and does not prove

The host uses a verified publisher journal. It enrolls and probes two synthetic durable subscriptions on a disposable QNX broker, not two unrelated old reports. A sacrificial copy verifies both initial queues. The original stopped backup is restored, the approved journal is applied once, and the same resulting checkpoint is restored twice. Fresh retained reads surround each order. Both client IDs must resume without a new subscription. The host completes and observes the first worker's whole block before connecting the second. A digest of every joint readback is echoed on that run's QNX serial console before proceeding. Offline replay checks the same commands, broker replies, markers, checkpoint and host readbacks in sequence, not timestamps.

Mosquitto ran on QNX 8. The application ran on the **host**, using the observed logical updates and fresh copies of the approved application files in each order. Those files are independent starting assumptions, not reconstructed device history. The operator must trust the lab and checker: hashes detect changes against saved pins, not a dishonest recorder. The protocol check does not replay MQTT retries as additional application commits.

A careful manual comparison can find this overlap too. The value is checking the rule on each rehearsal and retaining what happened. This covers two serial schedules and saved boundaries, **not** simultaneous execution, intermediate states inside a commit, unrestricted reconnect order, physical signs or deployment authorization.
