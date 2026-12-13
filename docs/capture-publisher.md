# From publisher settings to an observed QNX recovery decision

For a standard client that does not supply a change list, use the [Paho workflow with upstream 2.x releases](observed-publisher.md). This page describes the separate scripted workflow.

Start with a logical seed and a small list of changes, not network packets. The supplied lab publisher sends real retained MQTT messages using a disposable QNX guest. Another guest copy rehearses recovery from the exported baseline and acknowledgements. No broker, SDK or image is bundled. No production data or live endpoint is needed.

## Check the recordings without QNX

Run each command separately in the project root. A known refusal returns a nonzero status by design.

```sh
python3 rollback.py example desk --plan backup-positive
python3 rollback.py example desk
python3 tests/test-publisher.py
```

The first returns **HOLD (2)**: the deleted spring banner returned, even though the other three requirements passed. The second qualifies the complete backup and journal plan **(0)**. Missing or inconsistent evidence stops the check **(3)**. Both commands verify the [source recording](../evidence/publisher/desk/) before replaying the [destination evidence](../evidence/import/desk/). The tests include a copy missing a real PUBACK. These commands do not boot a guest.

## 1. Describe the case

Use separate files for distinct roles. Never put credentials, private topics or customer payloads in them. The recordings contain exact data.

* The [publisher](../examples/publisher/desk.publisher.json) has the seed at revision 216, an approved source broker version and hash, and four ordered actions. A put is a nonempty string. A delete must be explicit with a null value.
* The [operator requirements](../examples/publisher/desk.requirements.json) specify the same gateway and release, base revision, **independently known final revision 220**, intended destination version, and exact values or deletions expected after restart. Never infer this watermark from a surviving journal or derive acceptance values from the checker output.
* The [image profile](../examples/import/packing.target.json) names a compatible disposable target by version, binary and image hashes, and shell readiness marker. It is shared with the earlier import example. Use trusted build records for your own image. Preserve its pins outside the output directory.

To make a different scenario, copy the JSON files and change the synthetic inputs and requirements independently. No Python changes are needed. The publisher and application import accept 1 to 8 exact topics and 1 to 16 consecutive changes. Topics use 1 to 96 ASCII letters, digits or `_./-`; the prefix `rpctl/` is reserved. A value is **1 to 512 bytes of printable UTF-8**, measured after JSON decoding, not in characters. One line of JSON inside a string is fine. A control character, raw binary, wildcard or unlisted topic is not. Use a JSON null and an explicit delete operation to remove a value. Keep each input file below 64 KiB. Do not alter real settings to fit the lab.

For a working input at both size limits, inspect the [kiosk publisher](../evidence/publisher/kiosk/source/writer.json) and [separate requirements](../evidence/publisher/kiosk/source/requirements.json). This case uses a multilingual receipt template, a deleted banner and `site/01` = `test`. The latter has a combined length of 11 bytes, a shape that failed on the older TELNET transport. `python3 tests/test-publisher.py` checks the actual [source](../evidence/publisher/kiosk/) and [recovery](../evidence/import/kiosk/) recordings without QNX.

## 2. Check compatibility before boot

The following is a complete example for a POSIX shell. Keep the variables in the same shell. If there is no guest, run the first command only. It checks the input files and prints their digest, not a recovery decision.

```sh
APP=examples/publisher/desk.publisher.json
GOAL=examples/publisher/desk.requirements.json
TARGET=examples/import/packing.target.json
python3 rollback.py preflight --publisher "$APP" --requirements "$GOAL" --target "$TARGET"
```

For a new run, use Python 3.10+ and `qemu-system-x86_64` on a compatible host. Start with the [dedicated comparison image](mandatory-rollback.md#3-generate-a-new-qnx-recording). The validated host was macOS with QEMU 11.1.3 and a prebuilt QNX 8.0.0 x86pc image. This particular desk recording uses the historical pair. Never run these old brokers in production.

The guest needs the [documented flat disk and serial shell](imported-release.md#3-rehearse-on-a-disposable-licensed-guest), an unused scratch directory, standard image tools including GNU awk with TCP sockets, `timeout`, `sleep` and `base64`, `/system/rollout-proof/bin/verify-sha`, the destination `mosquitto-v1` and source `mosquitto-v2`. These are fixed slot names. The approved hashes and version banners must match. A plain QNX installation is not enough. The sample image runs its original comparison automatically before the lab starts. The [QNX Ports build instructions](https://github.com/qnx-ports/build-files/tree/main/ports/mosquitto) are a separate Linux SDK route, **not** evidence that another broker version or guest works here. Do not use a live system or unrelated image. Place only `ifs.bin`, `disk-qemu` and `disk-qemu.vmdk` in **two separate disposable copies**.

```sh
CAPTURE_GUEST=build/capture-guest
RECOVERY_GUEST=build/recovery-guest
python3 rollback.py preflight --publisher "$APP" --requirements "$GOAL" \
  --target "$TARGET" --guest "$CAPTURE_GUEST"
python3 rollback.py preflight --publisher "$APP" --requirements "$GOAL" \
  --target "$TARGET" --guest "$RECOVERY_GUEST"
```

Point these variables at your own two copies. Preflight checks QEMU presence, flat disk layout, image digests, settings, scope and watermark. Guest utilities, shell readiness, binary identities and actual MQTT delivery are checked during execution. For the exact supplied files the input digest is shown below. For a different case, review the files and use the new digest.

## 3. Capture a real synthetic publisher session

Use a new output path for each attempt. The producer reads seeded values via fresh subscriptions after a broker restart, then a separate publisher process checks and flushes each actual acknowledged change. Source persistence is checked after another restart. A complete export is not issued on missing acknowledgement or inconsistent readback.

```sh
INPUT=666f376f74243e44a6b041d7e2bc20ed5bca144a5fb6868d9e1cb8e448fb4f37
SRC=build/desk-export
python3 rollback.py publish --publisher "$APP" --requirements "$GOAL" \
  --target "$TARGET" --guest "$CAPTURE_GUEST" --pin "$INPUT" --out "$SRC"
```

The command writes `baseline.json`, `journal.jsonl`, `contract.json` and the raw source evidence in `source/`. There is no packet extraction step. Save the two printed hashes separately. **Source success is not a rollback decision.** You can recheck a fresh export with `python3 rollback.py verify-source --record "$SRC" --receipt "$SOURCE_RECEIPT"` after assigning the printed, run-specific source receipt to that variable.

## 4. Test recovery on the other guest

Review the frozen contract. Use the printed contract digest, not the source receipt. With the exact sample inputs and image the expected contract digest is:

```sh
CONTRACT=59174a68f2427207c2a7136ed4c0723657514c782fcbf44fb12607de2a8732ae
python3 rollback.py rehearse --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --baseline "$SRC/baseline.json" --journal "$SRC/journal.jsonl" \
  --guest "$RECOVERY_GUEST" --out build/desk-trial
```

Expect one requirement met by the backup, three by changes on an empty broker, three by positive writes on a restored backup and all four by the complete journal. Each tested plan survives a separate process restart before observation. To require a specific proposed plan, add `--plan backup-positive` and use a new output folder. The expected result is HOLD (2), even when another plan qualifies.

## 5. Verify that exact destination recording offline

Keep the **Receipt SHA256** printed by `rehearse` separately from the run. It is different from the source receipt, the input digest and the approved contract digest. In the same shell, set `DEST_RECEIPT` to that saved 64 character digest, for example with `DEST_RECEIPT=...` replacing the dots with the digest. On another machine, also bring the project, the approved contract and the destination record and set `SRC` and `CONTRACT` again. Do not calculate a replacement from the record being checked.

```sh
: "${DEST_RECEIPT:?Set DEST_RECEIPT to the saved rehearsal hash first}"
python3 rollback.py verify --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --record build/desk-trial --receipt "$DEST_RECEIPT"
python3 rollback.py verify --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --record build/desk-trial --receipt "$DEST_RECEIPT" --plan backup-positive
```

The first check repeats the qualified 4/4 decision (exit 0). The second checks the **same** recording under an explicit proposed plan and returns HOLD (exit 2). A wrong receipt or incomplete recording stops verification (exit 3). No guest or new publisher is started.

## 6. Refuse incomplete evidence

To test a missing record without editing the original export, run the following negative control. The independent watermark must remain at 220. Expect STOP (3) **before boot**.

```sh
head -n 3 "$SRC/journal.jsonl" > build/truncated-desk.jsonl
python3 rollback.py rehearse --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --baseline "$SRC/baseline.json" --journal build/truncated-desk.jsonl \
  --guest "$RECOVERY_GUEST" --out build/rejected-desk
```

## Trust boundary

New publisher and import runs use the image's GNU awk TCP socket on 127.0.0.1 with no TELNET transformation. The runner sends a standard MQTT DISCONNECT after two guest seconds, reads through broker EOF, and checks protocol responses including the retained control. A timeout or missing acknowledgement stops the check. It never falls back to the previous channel. The channel is recorded in both requests; earlier archives still replay their original commands. The separate [legacy fixture](mandatory-rollback.md) retains its previous limits.

These are isolated QEMU snapshots with no external network interface; all synthetic broker traffic stays on guest loopback. Wire receipts are checked against the independent release request. A retained control in each observation session must also be delivered before a missing topic can count as absent. Absence is bounded to a two second guest exchange, not proof of permanent deletion.

Trust the publisher, host, image and the issuer of the approved requirements. The two roles have separate inputs, not independent cryptographic identities. Hashes bind files and sessions, not authorship, latest revision or completeness outside the declared stream. Do not infer production suitability, arbitrary broker support, concurrent consistency, recovery of queued messages, uptime or permission to deploy. See [caller-owned exports](imported-release.md) for the existing wire-level import route.
