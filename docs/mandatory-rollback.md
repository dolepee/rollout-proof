# When the updated gateway service cannot stay

An operator has a backup from before a configuration change. The application has since acknowledged writes and deletions. A process being ready is necessary but not enough. Which state can a freshly restarted process actually deliver?

This lab uses **synthetic settings only** and a disposable x86 64 QNX 8.0.0 comparison image in QEMU. Its Mosquitto 1.5.5 and 1.5.6 binaries are historical test fixtures, not supported deployment choices. [Mosquitto 1.5.6 was a security update](https://mosquitto.org/blog/2019/02/version-1-5-6-released/). Do not point this tool at a live gateway or connect clients. The withdrawal is a simulated business requirement, not advice to downgrade.

## 1. Try the operator decision without QNX

Use Python 3.10+ from the project root. No packages, network, broker, QNX licence or guest needed to check these two recordings.

```sh
python3 rollback.py example line --plan backup-positive
echo "$?"     # 2: the retired setting came back
python3 rollback.py example line
echo "$?"     # 0: backup-journal met all four requirements
python3 rollback.py example field --json
```

Each recording came from a separate fresh QNX guest snapshot. These examples consume serial observations and independently recorded publisher acknowledgements. No result table is an input. To inspect the exact inputs, compare the [line policy](../examples/recovery/line.policy.json), [application input](../examples/recovery/line.writer.json), [acknowledgements](../evidence/recovery/line/journal.jsonl) and [guest transcript](../evidence/recovery/line/serial.jsonl).

| Exit | Meaning | Action |
| --- | --- | --- |
| 0 | A tested plan met this contract after restart | Consider that plan for further validation. Not deployment authority. |
| 2 | The requested plan failed at least one observation, or no measured plan qualified | Hold that plan. A listed alternative never silently replaces a requested plan. |
| 3 | The evidence is absent, inconsistent, out of scope or not bound to the request | Stop. Obtain a valid run; do not infer that an untested plan works. |

An explicit plan is one of `backup`, `empty-changes`, `backup-positive`, `backup-journal` and, when supplied, `inventory`. Automatic selection prefers a verified complete inventory, then a sufficient backup, then a sufficient change set applied to an empty broker, then backup plus complete journal. The positive-only shortcut is a diagnostic control, not an automatic recommendation.

The **field** scenario is intentionally different: five requirements, two writes to the same setting and a separately supplied [complete inventory](../examples/recovery/field.inventory.json). An empty broker populated from that inventory meets all five requirements. It does not need the backup and journal to reconstruct those settings. Both are still collected as controls in this rehearsal.

## 2. Inspect the capture boundary

1. An operator supplies a policy digest **before** the guest starts. It commits to a gateway, release label, required older version, withdrawn version, revision range, application input digest, optional inventory digest and final topic requirements. A required value is a SHA256 of its exact ASCII bytes without a newline. JSON null means an explicit deletion is required.
2. The runner records the contract digest and a fresh nonce, boots the dedicated codelab image with `-snapshot -nic none`, checks QNX identity and both published broker fingerprints, then binds the session to the guest console. The image's original two-message comparison runs first. The new rehearsal uses a separate data directory and loopback listener.
3. It seeds the old broker, cleanly stops it and fingerprints its backup. A [separate publisher process](../recovery/writer.py) gets the ordered input file and no desired outcomes. It checks the raw publish and acknowledgement bytes returned via the host transport. It appends each accepted operation and its previous digest to a journal and flushes it to disk before sending the next operation. The journal starts from this session and backup. A retained empty publish is an explicit delete per [MQTT 3.1.1 section 3.3.1](https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/mqtt-v3.1.1.html).
4. The newer broker is stopped and started again. The persisted source state must match the contract. Only then is it withdrawn. The runner will not start it again in this trial and saves its database separately.
5. The [rehearsal engine](../recovery/engine.py) rereads the actual persisted journal, checks continuity against both the frozen writer input and the guest exchanges, and tries each plan in isolation. Plans either start empty or use a verified byte-for-byte copy of the original backup. No replay payload comes from an expectation hash or from guessing what silence meant.
6. Each plan must survive another **older** broker process restart. A fresh MQTT session checks each topic. Each non-control probe also subscribes to a known positive setting in the same session. A deletion requires a granted SUBACK and a retained positive control with no retired payload during a bounded two second guest exchange. It is not proof of permanent absence. The runner rechecks both original database hashes before closing.
7. The operator keeps the printed receipt digest in a separate trusted release record. Verification replays the expected commands against archived serial data, never executing the contents of the archive. Independent pins detect substitutions; the recordings alone are not a hardware attestation, monotonic clock or proof of authorship.

## 3. Generate a new QNX recording

The [original codelab ZIP](https://github.com/dolepee/rollout-proof/releases/download/qnx-046ba62/rollout-proof-046ba62-codelab.zip) contains the source bundle, instructions and comparison image builder. Use its first build section on a licensed QNX SDP 8.0 x86 64 Linux host with the SQLite package. The source bundle is `046ba62280435204897541121c04d7fc00226837`. The new host runner lives in **this checkout**, not in that earlier ZIP.

On a macOS or Linux host with Python 3.10+ and `qemu-system-x86_64`, place a dedicated disposable copy of the comparison image's `ifs.bin`, `disk-qemu` and `disk-qemu.vmdk` in `build/comparison`. The tested image used a single flat data file and the standard developer serial console. This host runner uses the flat disk in snapshot mode. No physical device, new service or inbound host port is needed. Never use an image containing private files, unrelated data or active applications.

The recorded runs used a prebuilt image and QEMU 11.1.3, not a freshly recompiled SDP per trial. The two pinned target hashes in [contract.py](../recovery/contract.py) are the same as the original published QNX comparison. A different binary, guest ABI, boot flow or toolchain output will stop verification. Do not substitute an unreviewed fingerprint just to make a run pass.

```sh
python3 rollback.py rehearse \
  --contract examples/recovery/line.policy.json \
  --pin 33be3c4698f255a23c3c359dd17780b544d78bd44dcf813ccc623c11f26a5b43 \
  --writer examples/recovery/line.writer.json \
  --guest build/comparison --out build/my-line
```

Use a fresh output directory every time. Keep the printed receipt; do not calculate a replacement from possibly stale files. To check that exact recording later on a machine with no QNX tools:

```sh
python3 rollback.py verify \
  --contract examples/recovery/line.policy.json \
  --pin 33be3c4698f255a23c3c359dd17780b544d78bd44dcf813ccc623c11f26a5b43 \
  --record build/my-line --receipt "$SAVED_RECEIPT" --plan backup-positive
```

The equivalent second trial adds a complete current inventory:

```sh
python3 rollback.py rehearse \
  --contract examples/recovery/field.policy.json \
  --pin 28f096bb5a3a7823f2d24a98f3a3cc4fb5d4d43c3bfb3c7b369258150afcd751 \
  --writer examples/recovery/field.writer.json \
  --inventory examples/recovery/field.inventory.json \
  --guest build/comparison --out build/my-field
```

## 4. Change a synthetic workload

Use a copy of the example files. Specify the release label and ordered publisher intentions independently from the service requirements. Every change increments the sequence exactly once from the backup's base revision. A put needs a nonempty string. A delete needs `"op": "delete", "value": null`. The required positive witness must be present in the seed and later updates. Pin the SHA256 of each exact input file, including formatting, in the policy. Set the desired value digests independently, then save the policy SHA256 outside the run folder before capture.

For example, use `printf %s green | shasum -a 256` for one value and `shasum -a 256 file.json` for a file. The small client supports 2 to 8 exact topics of 1 to 22 ASCII letters, digits or `_./-`, 1 to 16 updates, and printable ASCII values of 1 to 24 bytes. For these fixtures the in-guest curl loopback transport cannot distinguish a CR followed by NUL. Topic and value pairs totaling 11 bytes are refused rather than silently interpreted. This is not a general MQTT client.

Run `python3 tests/test-rollback.py` to check both recordings and refusal cases without a guest.

## Limits

* A controlled, single writer and simulated release policy. No production traffic, commercial deployment or external customer evidence. The publisher is a distinct process, not a separate trust authority. The host controls the transport and the archive.
* The QNX binaries, persistence files, process lifecycles and network stack are real. The persistence boundary is **not unique to QNX**. No real-time latency guarantee follows from guest time. The separate native pulse and IPC tests elsewhere in this repository are not part of this broker trial.
* Covers only explicitly listed retained settings. No assurance about other topics, subscriptions, queued data, ACLs, idempotence under concurrent writers, interrupted recovery or long-term retention. No live isolation switch, deployment or automatic reconnection exists.
* Raw recordings include the synthetic values. Never provide credentials, private topics or actual customer data. Keep the policy and receipt pins separate from the evidence when using a new trial. A replay cannot independently know that a supplied contract is the latest authorized one.
