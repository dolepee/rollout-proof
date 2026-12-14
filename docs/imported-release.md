# Use an existing application journal

**What it decides.** A release engineer needs to return to a chosen broker version. A process can answer a health check yet serve a deleted or stale setting. Qualify the retained state before reconnecting any application. This program does not reconnect clients or change a live broker.

**What you bring.** A logical baseline export, a closed publisher journal, an independently written release requirement, and a dedicated, compatible QNX guest if running a fresh trial. Use non-sensitive test data: the records contain exact payloads. No source edits are required for the supported interface.

## Check the example without a QNX licence

Use Python 3.10+ from the source root.

```sh
python3 rollback.py example packing --plan backup-positive
python3 rollback.py example packing
python3 rollback.py example packing-hold
python3 tests/test-import.py
```

Run them individually. The expected exits are 2, 0, 2 and 0. Examples are checks of recorded results, not fresh boots. The test independently extracts the baseline subscriber values and the three raw PUBLISH / PUBACK pairs from the [separate source transcript](../examples/import/packing.source.json), then compares them to the files used by the rehearsal.

A synthetic packing station exported paper size, language and a setting later deleted. Its publisher then put style `plain` at revision 901, explicitly deleted the retired setting at 902, and put style `bold` at 903. A fresh guest snapshot replayed the export into a destination broker and measured four plans.

| Plan | Requirements met | Reason to hold |
| --- | ---: | --- |
| `backup` | 2/4 | The old setting returned and style was missing. |
| `empty-changes` | 2/4 | The two unchanged settings were lost. |
| `backup-positive` | 3/4 | The retired setting returned. |
| `backup-journal` | 4/4 | None within this contract. |

A separate [negative control](../examples/import/packing-hold.requirements.json) requires `compact` rather than `bold`. The same exported files were tested on another fresh snapshot and **all four plans failed**. The requirement was not inferred from observed state.

## 1. Collect and review the four inputs

Copy the examples outside the repository for another application. The format is deliberately narrow.

* [requirements](../examples/import/packing.requirements.json): independently specify the gateway, release, exact destination version, baseline revision, **known last acknowledged revision** and every required topic. Use a string for an exact retained value, or JSON null for an explicit deletion. Set that upper revision from a separate application high water mark, not from the last surviving journal line.
* [baseline](../examples/import/packing.baseline.json): a map of present retained values as of the stated revision. This is a logical export, not the original database file. The experiment reconstructs a backup on the destination from these values.
* [journal](../examples/import/packing.journal.jsonl): one JSON object per acknowledged change in order. Each row has gateway, release, sequence number, operation (`put` or `delete`), and the actual MQTT 3.1.1 wire packets as `publish_hex` and `puback_hex`. Collect these from the publisher, not from a desired end state. The adapter checks one retained QoS 1 PUBLISH with DUP clear, one matching PUBACK and a unique packet identifier per row in this short export. An empty retained payload and an explicit delete operation must agree. Any required absence must be covered by an explicit final delete in the journal. Never infer deleted state from silence.
* [target](../examples/import/packing.target.json): a profile supplied by the owner of the disposable build. Pin the destination executable, `ifs.bin`, flat `disk-qemu`, version string and the exact complete text line announcing a ready serial shell. Use the digests from your own trusted build, not a failing untrusted image. The included target describes the recorded test image only.

The supported set is one closed stream of 1 to 16 ordered events and 1 to 8 exact topics in total. Topics contain 1 to 96 ASCII letters, digits, underscore, slash, dot or hyphen. The `rpctl/` prefix is reserved. Values contain 1 to 512 bytes of printable UTF-8. Keep each input below 64 KiB. The [new TCP channel](capture-publisher.md#trust-boundary) preserves retained frames with a combined topic and payload length of 11 bytes. There is no wildcard, arbitrary binary payload, multiple concurrent writers or packet identifier reuse support. The export must be complete for its declared scope. Do not manufacture packets or reassign identifiers when the source does not meet this format.

## 2. Freeze a contract without booting QNX

```sh
mkdir -p build
python3 rollback.py prepare \
  --requirements examples/import/packing.requirements.json \
  --target examples/import/packing.target.json \
  --baseline examples/import/packing.baseline.json \
  --journal examples/import/packing.journal.jsonl \
  --out build/packing.contract.json
```

The output path must not exist. The supplied example should produce `0697785522a1f4aacd2e6a6b7434bef66902d73cde752a4824fda2f0c6deba14`. Preparation is not a successful trial. Review the frozen file and store its printed digest independently in your release record. A missing acknowledgement, sequence gap, mismatched receipt or stale baseline must be resolved at the source. Never regenerate requirements from the observed result.

## 3. Rehearse on a disposable licensed guest

The run host needs Python and `qemu-system-x86_64`. The validated setup was QEMU 11.1.3 on macOS with a prebuilt QNX OS 8.0.0 x86pc comparison image. See the [licensed image build instructions](mandatory-rollback.md#3-generate-a-new-qnx-recording). No guest image, SDK or broker binary is distributed here. Never use a live system, an untrusted image, or an image with unrelated applications or private files.

The target interface is a dedicated **test** guest with `ifs.bin`, a flat `disk-qemu` and the codelab's relative `disk-qemu.vmdk` descriptor. It needs the standard QNX development serial console with command echo, an empty /data/rp scratch location, the shell tools from the codelab image (including GNU awk with TCP support, timeout, sleep and base64), and a preinstalled compatible Mosquitto destination in `/system/rollout-proof/bin/mosquitto-v1` plus the image's `verify-sha` utility. The slot name does not establish the version: the operator's approved hash and version banner must both match. The packing example uses a historical test profile. The [Paho lab](observed-publisher.md) uses a second tested profile with a freshly built 2.0.23 destination and no broker at boot. A stock QNX installation without these pieces is **not** a supported target.

Place a disposable copy of your compatible image in `build/comparison`. The original test image also runs its earlier two-broker comparison at boot. The **imported** workload starts only after the ready line and launches only the destination slot in a separate scratch area. It never creates new source-side acknowledgements.

```sh
python3 rollback.py rehearse \
  --contract build/packing.contract.json --pin "$APPROVED_CONTRACT_SHA" \
  --baseline examples/import/packing.baseline.json \
  --journal examples/import/packing.journal.jsonl \
  --guest build/comparison --out build/packing-run
```

Set the shell variable to the independently approved contract digest first. Use a new output directory for every run. Add `--plan backup-positive` to require an explicit decision on that plan, or `--json` for an integration. Four plans are measured even when one is requested. The runner uses a QEMU overlay with the network card removed and guest loopback only. It verifies both image hashes before and after. It tests each proposed recovery following another destination process restart. Per-plan control data is written alongside the test data **before** restart. Each topic must get a granted SUBACK and a retained positive control in the same session. A missing control is inconclusive, not a successful deletion. Absence means no retained response for the topic during a two second guest exchange, not a permanent guarantee.

## 4. Recheck the exact receipt offline

Save the printed receipt hash separately. Move the record directory and approved contract to the reviewer with the two trusted digests.

```sh
python3 rollback.py verify \
  --contract build/packing.contract.json --pin "$APPROVED_CONTRACT_SHA" \
  --record build/packing-run --receipt "$SAVED_RECEIPT_SHA" \
  --plan backup-positive
```

* **0, qualified in rehearsal:** a tested candidate met this exact contract. Do not treat this as deployment authority.
* **2, HOLD:** measured state contradicts the requested plan or none qualifies. Do not silently substitute a suggested alternative.
* **3, STOP:** evidence is missing, contradictory or unsupported. Obtain a valid run before deciding.

### Read guest timing in JSON

```sh
python3 rollback.py example packing --plan backup-positive --timing-json
```

Use `--timing-json` instead of `--json` on `example`, `verify`, `check-gate`
or `rehearse`. A measured decision still has the same status and existing
fields. The opt-in `guest_timing` object (schema `qnx-guest-timing/1`) identifies
`recorded-guest-run` or `current-guest-run` as its source and states whether
this invocation started a guest. The two seconds is the configured window
for the retained-absence probe, not a measured runtime, a fresh boot for an
offline check, or proof of permanent absence. An imported journal adds no
claim about the original source environment's timing. STOP has no timing
object because no complete observation was verified. Plain `--json` is
unchanged.

The operator must trust the input issuer and maintain an independent high water mark and pins. A matched PUBACK demonstrates protocol acknowledgement within the export; it is not a signed proof that a writer was authentic, nothing was omitted, or the source persisted every operation. The host and its test image are trusted. The archive detects substitutions against retained pins; it cannot tell that the operator has selected an obsolete but internally consistent release. No production connection, uptime, round-trip latency, session recovery, queued message or general losslessness claim follows. The example uses old broker versions solely as isolated historical fixtures.
