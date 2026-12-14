# Check a stock host checkpoint before spending time in QNX

This is a host-only veto. It does not run an application, a broker, or an
SDK. It never approves a rollback. The first supported profile,
`ekuiper-file-latest-route/1`, is deliberately small: isolated Linux
eKuiper 2.4.5 checking a closed state written by 2.4.5 or rewritten by
2.5.0-alpha.5, one file-only latest-route rule, no network or live device.
A verifier does not authenticate the capture operator.

A reboot banner is not evidence that the old app opened its saved rule
state. Test on copies using the same old executable, exact same approved
effective configuration, and same read-only probe. First verify the
pre-rewrite positive control. Then try the independently selected backup.
Do not import the bootstrap rule again on established state.

## Prepare the packet in an authorized isolated host

The independently reviewed comparison ticket uses
`rollout-host-checkpoint-approval/1`. Record the exact old and rewriting
archive/executable SHA256s, independent expected saved route, and exact probe
file SHA256. Pin the **actual** effective old runtime configuration at prelaunch,
including startup arguments, the configuration-related environment and file
bytes, not a template. Preserve both original prelaunch approval hashes and
their observed record hashes, and the shared prelaunch policy hash. Use an isolated disposable working location to
make both arm inputs byte-identical. Pin the saved rule and stream metadata.
For each compatible closed synthetic state, pin all five state files and a
read-only query of the latest checkpoint row number, hash and known encoding.
A raw route string found in a row is not proof that the old app loaded it.

Each sealed `rollout-host-checkpoint-observation/1` preserves the original
capture policy, prelaunch approval and observation hashes. It repeats the
observed executable, actual effective configuration hash captured before
launch, the exact probe, checkpoint readback, preserved original state and
independently read rule and stream metadata. A portable comparison ticket
prepared after capture must link these original prelaunch pins, not imply
a new approval was witnessed before the application started. Include the complete ordered file sink rows and any exact
stock decoder refusal, with bounded normal start and clean stop observed.
No binary, database, application commands, or runtime is needed to verify
these portable records. Do not interpret a hand-authored record as a capture
or recompute a trusted SHA256 from an unknown packet.

This profile accepts finite probe rows with strictly increasing integer
sequence IDs, `kind: probe` and `route: no-update`. The probe does not
rewrite expected state so the echoed active route can be used as its reopened
value. After a matching reference control, a complete capture of the
requested checkpoint that emits only one of two expected rows is **BLOCK**,
as is an observed order or value mismatch. An incomplete capture or silence
without a corroborated refusal is **UNKNOWN**. To block on an explicit old
checkpoint decoder refusal, the sealed observation must
also contain the separately witnessed envelope row format and no emitted
probe rows. It does not say that the saved route was erased.

### Portable record fields

The comparison ticket identifies the profile, the shared original capture
policy SHA256, two exact eKuiper build pins, effective prelaunch configuration
SHA256, original probe SHA256, independent expected route, and identical
persisted rule/stream fingerprints. **checkpoints.reference** and
**checkpoints.rewritten** each contain:

* **files**: a SHA256 map for **checkpoint.db**,
  **connections/connection.yaml**, **extState.db**, **sqliteKV.db**, and
  **trace.db** from that stopped input.
* **latest_key**, **latest_row_sha256**, and **encoding** from the independently
  read closed checkpoint. The supported labels are **legacy-gob-map** and
  **gob-checkpoint-envelope**. A label is not evidence without a trusted
  readback of the source.
* **capture_approval_sha256** and **capture_observation_sha256**: the separately
  saved original prelaunch approval and captured result for that exact arm.

Each normalized observation repeats the approved scope, includes that exact
checkpoint record as **saved_checkpoint** and the protected original hashes
as **preserved_files**, sets **closed** and **normally_started** only for
witnessed conditions, and supplies the actual **probe_outputs** with
**seq**, **kind**, **route**, and **active**. Set **decode_error** to null unless
the scoped capture contains the stock checkpoint refusal. Verify the
original source files, actual runtime configuration and capture before
normalizing. The comparison ticket and its normalized observations are not
replacements for those original records.

## Recheck without the app, databases or QNX

Run from a checkout with the reviewed, canonical JSON files and independently
saved pins. For records, canonical JSON is compact ASCII JSON with sorted
keys, escaped non-ASCII and exactly one trailing LF. The probe input is pinned
by its real bytes, not reserialized.

~~~sh
python3 rollback.py check-host-preflight \
  --approval approval.json --approval-pin "$APPROVAL_SHA256" \
  --probe rollback-probes.json \
  --reference old-reference.json --reference-pin "$REFERENCE_SHA256" \
  --observation selected.json --observation-pin "$OBSERVATION_SHA256" \
  --case rewritten --json
~~~

Use `--case reference` to check the exact pre-rewrite input instead. A
positive reference is never silently substituted for a rejected rewrite.

| Exit | Decision | Meaning |
| --- | --- | --- |
| 0 | PROCEED_TO_REHEARSAL | The selected, exactly approved host control met the saved-state and probe obligations. Still needs independent QNX rehearsal. |
| 2 | BLOCK | Complete trusted evidence showed the selected checkpoint cannot pass the narrow host check. |
| 3 | UNKNOWN | Missing or inactive control, unsupported or mixed evidence, changed inputs, or incomplete proof. |

A competent operator can also read the stock decode error, reopen the saved
checkpoint metadata and inspect the file sink directly. This command makes
that same scoped decision portable and makes it harder to reuse for a
different binary, configuration or backup. It claims neither native QNX
behavior nor a faster or uniquely capable test.
