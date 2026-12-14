# Rehearse a stopped checkpoint you already made

Use this mode when the same approved MQTT journal can play differently against
two **existing lab backups**. A new subscriber can get the right ending state
while an old durable station still has a value waiting.

This is not a way to load production backups. Use only your own stopped synthetic
Mosquitto 2.0.23 checkpoint made on a licensed, isolated QNX 8 x86pc lab, from
the same pinned broker build as the destination. Do not supply live files,
untrusted database artifacts, credentials, customer data, or raw guest images.
The same two approved clients must already have their durable exact-topic
subscriptions. No subscriber is enrolled, replaced or reset for you. This
is a rehearsal and never controls connected clients.

## Recheck two observations without a guest

The verified source sequence contains three identical `pocket` writes on
`library/rack`; it also removes an old promotion and sets the edition.
Two previously stopped brokers had the same retained baseline. Their station
queues were different.

| Requested full journal on restored checkpoint | Returning station | Returning auditor | Decision |
| --- | --- | --- | --- |
| Empty station queue | pocket, pocket, pocket | pocket, pocket, pocket | Qualified in rehearsal |
| A pending folio before this window | folio, pocket, pocket, pocket | pocket, pocket, pocket | Hold |

All four final retained settings matched in both runs. Compact replay lost
two audit entries even in the empty case. An independently prepared backup
with no durable station session stopped before any journal replay. A separate
manual check can observe the same difference by reconnecting the same durable
clients on sacrificial copies without subscribing again. The tool preserves
the approved inputs, the native observations and the requested decision
together so teammates can recheck them.

```sh
source=adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f
python3 rollback.py check-shared --record evidence/checkpoint/source --receipt "$source" \
  --plan session-journal --trial evidence/checkpoint/empty \
  --run 2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16 --result d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf
# QUALIFIED IN REHEARSAL (0)
python3 rollback.py check-shared --record evidence/checkpoint/source --receipt "$source" \
  --plan session-journal --trial evidence/checkpoint/pending \
  --run e1cc4640e91f871b99c8dd8e0cfe3f5f0223ae4d093a401b83877170f70ebc66 --result 120c9064abd11dd99a27905440e3c8900b194b703e258e912b1a852956294865
# HOLD (2): the old station must not act on folio.
```

The replay requires Python 3.10+ and this checkout, not an SDK, guest, database
artifact, host application, or network. Use the saved source, run and result
pins from capture, not replacements computed from files under review.
The native broker observed subscriber deliveries, not persisted app effects.

## Check both apps after the owned backup

A qualifying **qnx-shared/2** result can feed the [paired app readback](shared-app.md)
without reconstructing an empty broker. Use the same source, broker run,
result and owner-requested plan. The app approval pins the restored backup,
the post-replay checkpoint, both original client IDs and the exact recorded
delivery streams. It also requires independently approved local starting
app snapshots and readback observers. No session is enrolled or replaced.

~~~sh
python3 examples/checkpoint/app-readbacks.py
~~~

This verifies the recorded QNX and host receipts offline. The empty checkpoint
qualifies when both host outcomes are right. The pending checkpoint **holds
before app preparation** because the station received folio first. The same
qualifying empty checkpoint **holds at the app check** when an older SQLite
schema silently commits just one of three pocket values. Git uses the intended
local Git backend on both application arms. Add **--rerun** to perform fresh
stock Git and SQLite work in temporary host directories using the same saved
deliveries. This does not boot QNX, execute apps on QNX, run live MQTT clients,
or claim that any application used the native guest's filesystem.

A selected **--case healthy** or **--case legacy-audit** returns its own decision
code (0 or 2); **--case pending-delivery** returns 2 without any app observations.
The all-cases command exits 0 if all expected decisions reproduce. Replay
needs only Python; rerun needs the same stock host tools described in the
app guide. For your own receipts, run **shared-app-plan** and **check-shared-app**
as in that guide, using the imported broker receipt. Do not provide the raw
backup or transport it with the app readbacks. A source, checkpoint, app run
or observer mismatch stops rather than silently accepting a different approval.

## Bring your own isolated lab checkpoint

1. Set up your approved [QNX source and destination lab](observed-publisher.md),
   [verify the closed source export](shared-topic.md#run-your-own-release-check),
   and save its source receipt separately. Use the approved Mosquitto 2.0.23
   destination built for QNX 8 x86pc.
2. On your own isolated lab broker, stop the compatible process normally and
   save a standalone `mosquitto.db`, no larger than 16 KiB for this mode.
   Save the digest separately at capture. Keep the database and its digest
   private. Do not open the original with a broker; only work on copies.
3. Review your independently declared [station](../examples/checkpoint/station.json),
   [audit](../examples/checkpoint/audit.json) and
   [checkpoint facts](../examples/checkpoint/pending.facts.json). These example
   facts describe the result above; they are not defaults for another lab.
   Bind to your exact gateway, release, base, tip, topic, IDs and broker hash.
   Keep `resume-required` and no replacement ID. The classic mode requires
   no audit backlog; use the separate [known audit backlog mode](#preserve-a-known-pending-audit-queue)
   when you have independently recorded pending audit history.
   Independently declare the exact pre-window station messages in order
   (or `[]`). If you do not know the expected starting queue, do not pass
   one off as empty. A bounded manual probe on a sacrificial copy can inform
   your review, never silently rewrite the requirements. This mode supports
   up to 16 deliveries on the named topic, including the pre-window queue.
   Already in-flight retries on initial connect, unknown identities,
   arbitrary database formats, and cross-version checkpoint migration are
   outside both checkpoint modes.

```sh
: "${SOURCE_SHA256:?Use your independently saved source pin}"
: "${CHECKPOINT_SHA256:?Use the digest saved when you stopped your lab broker}"
record=build/your-verified-source
backup=build/private/your-stopped-lab.db
trial=build/your-checkpoint-trial
plan=session-journal
python3 rollback.py shared-plan --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --station your-station.json --audit your-audit.json \
  --checkpoint "$backup" --checkpoint-pin "$CHECKPOINT_SHA256" \
  --checkpoint-facts your-checkpoint-facts.json --out "$trial"

# Review the preparation output and hold the approved run pin separately.
: "${RUN_SHA256:?Use the reviewed run digest}"
python3 rollback.py run-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" \
  --guest build/destination-guest --checkpoint "$backup"

# Keep source, run and result pins in your approved handoff.
: "${RESULT_SHA256:?Use the saved result digest}"
python3 rollback.py check-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256"
```

**STOP (3)** if the checkpoint checksum, broker build, independently
declared state, client session or recording cannot be verified. Do not
change the digest or reuse an incomplete trial to get a result. An observed
stale value in the independently declared queue is a completed, **HOLD (2)**
outcome when it violates the station policy. A different plan never
substitutes for the requested plan.

The isolated guest verifies the supplied file digest, verifies the declared
retained baseline and both initial queues on a sacrificial clone, and starts
each plan again from identical original bytes. The host opens the original
file read-only. It does not import the backup broker's original
`mosquitto.conf`. The isolated destination uses the pinned lab listener,
queue defaults and persistence settings. A matching broker binary alone
does not establish matching deployment configuration. Offline replay
checks the native digest, restart markers and
both ordered delivery records against the saved pins. The transfer is omitted
from the receipt: it does not contain the raw database. It does contain
observed topic values and serial output; review before sharing. A digest does
not identify the author, attest that a backup came from a particular device,
certify that a recorder is trustworthy, or inspect unspecified client state.
The trusted operator supplies stopped, compatible provenance. Passing this
bounded rehearsal does not qualify a live system.

## Preserve a known pending audit queue

If the auditor already had queued updates at the backup boundary, the
existing empty-audit mode cannot qualify that backup. Opt in to the separate
**qnx-shared/3** mode only with an independently known prefix. Both original
durable clients must be kept; the station queue must start empty. This is
still a compatible, stopped Mosquitto 2.0.23 QNX lab backup with the pinned
lab broker and configuration, not an import of a live device or its config.

Supply the normal checkpoint SHA256 and facts. In the facts, name the exact
ordered **audit_pending** values. Independently keep a canonical JSON file
describing the previously acknowledged pending history, not a history
inferred from the backup's current retained value or the trial's own output:

~~~json
{"audit_id":"YourAudit","base":100,"checkpoint_sha256":"YOUR_APPROVED_CHECKPOINT_SHA256","gateway":"YourLab","history":["previous-A","previous-B"],"release":"YourRelease","schema":"qnx-shared-audit-prefix/1","station_id":"YourStation","tip":102,"topic":"your/setting"}
~~~

Use your real values. The pin identifies exact bytes: ASCII JSON with keys
sorted in every object, compact separators (`,` and `:`), non-ASCII characters
escaped as JSON `\uXXXX` (surrogate pairs for characters outside the Basic
Multilingual Plane), and exactly one trailing LF (`\n`). Literal UTF-8 for
non-ASCII values is not the same canonical byte representation. The parser
rejects duplicate keys and the serializer rejects non-finite numbers.

From the checkout root, convert a separately prepared draft containing your
real values using the same parser and serializer as the verifier. This
writes a new file and does not replace an existing approval:

~~~sh
(
  set -C
  python3 -B - draft-prefix.json > audit-prefix.json <<'PY'
import sys
from pathlib import Path
from recovery.contract import parse
from recovery.shared import canonical

sys.stdout.buffer.write(canonical(parse(Path(sys.argv[1]).read_bytes())))
PY
)
~~~

Review that output against the independent record of queued messages before
saving its SHA256. Keep the independently reviewed file's SHA256 outside the
trial; specify **--audit-prefix FILE --audit-prefix-pin SHA256** on
`shared-plan` with all three normal checkpoint flags. The prefix binds the
exact backup, release, topic and both client IDs. The audit policy's **history**
still covers only the verified new journal; do not duplicate the earlier
entries in that file. The combined audit delivery is capped at 16 values.
Never relabel an unknown queue as empty to get past preparation.

Use the normal `run-shared` and `check-shared` commands with the approved
source, request, result and requested plan hashes. The native probe on a
sacrificial restore must see exactly the two agreed starting queues without
resubscribing. Each plan then restores the unmodified original backup. Only
the new journal is published, not the prefix. The result separately checks
unchanged preserved checkpoints, both durable sessions, the full observed
payload history and that acknowledging the observed deliveries drained both
queues after a further restart. The app steps use the same prefix and new
journal; the app's separately approved **before** ledger is only what was
already persisted, not queued items it has not consumed.

* **STOP (3)** when the prefix is missing, wrong, ambiguous, or disagrees with
  the sacrificial probe, or when the capture is incomplete.
* **HOLD (2)** when complete evidence shows that the requested plan delivered
  a different ordered history, or when a separately verified app readback
  fails to persist the required effects.
* **Delivery exit 0** is not application qualification. Follow the
  [paired app check](shared-app.md) on the exact passing broker receipt to
  verify both saved application effects. A broker HOLD cannot start this step.

Packet IDs identify logical deliveries within these observed MQTT sessions.
Observed transport retries are acknowledged and not counted again; an
additional logical delivery counts even when its payload repeats. Payload
order here is not end-to-end revision identity for indistinguishable bodies,
an exactly-once guarantee, deployment approval or proof of a native QNX app.

## Check an owned backup with two known pending queues

The optional **qnx-shared/4** check is for an engineer who already has a stopped,
compatible lab backup and knows both clients' pre-window queues. For example,
resuming a station can apply an obsolete setting, while compacting the journal
can also remove a required audit event. All retained settings can still look
correct. If the station is genuinely replaceable and the original can stay
isolated, test a separate unused station ID with the full journal while keeping
the original durable auditor. Otherwise test the original identities only. A
passing alternative never overrides a blocked requested plan.

Use the same stopped Mosquitto 2.0.23 QNX 8 x86pc lab inputs, bounds and source
receipt as above. Independently author `station_pending` in the checkpoint facts
and the original auditor's ordered prefix. Both queues must be known and
nonempty, each bounded to 16 logical deliveries including the new journal. The
separate audit prefix covers only the pre-window entries, not any new write.
A sacrificial restore compares both exact queues before attempting any plan.
This does not support unknown queues, in-flight initial retries, new topics,
arbitrary state formats, production backups or a live broker configuration.

**If the original must resume:** keep `reconnect` as `resume-required`,
`replacement_id` as `null`, `old_stays_offline` as `false`, and choose
`session-journal` or `session-latest`. With `--dual-pending`, do not supply a
replacement approval. Requesting `journal-new-station` in that case stops.

**If a fresh station is allowed:** set `reconnect` to `new-clean-allowed`,
`old_stays_offline` to `true`, and name a separate `replacement_id`. The operator
must keep the original disconnected while the replacement is in use. Rollout
Proof exercises that premise in its isolated lab; it cannot fence production
clients or certify that a remote device stays offline.

Review and separately pin a canonical `replacement-approval.json` describing
that specific permission. Like the audit prefix, use canonical ASCII JSON,
sorted keys, compact separators, and one trailing LF; use the canonicalization
recipe above on the independently authored data. `facts_sha256` is the SHA256
of the canonical checkpoint facts, not the raw backup file or the current
retained values. The source and backup pins are the separately saved originals.
The record has these fields, with values replaced by your approved lab inputs:

```json
{
  "schema": "qnx-shared-owned-replacement/1",
  "gateway": "YourLab",
  "release": "YourRelease",
  "base": 100,
  "tip": 102,
  "topic": "your/setting",
  "source_sha256": "SOURCE_RECEIPT_SHA256",
  "checkpoint_sha256": "STOPPED_BACKUP_SHA256",
  "facts_sha256": "CANONICAL_CHECKPOINT_FACTS_SHA256",
  "audit_prefix_sha256": "APPROVED_AUDIT_PREFIX_SHA256",
  "station_id": "OldStation",
  "audit_id": "OriginalAudit",
  "replacement_id": "NewStation",
  "old_stays_offline": true
}
```

From the reviewed checkout use the ordinary prepare, native run and offline
check with a **fresh** trial folder. This example requests the replacement:

```sh
python3 rollback.py shared-plan --record "$record" --receipt "$SOURCE_SHA256" \
  --plan journal-new-station --station station.json --audit audit.json \
  --checkpoint "$checkpoint" --checkpoint-pin "$BACKUP_SHA256" \
  --checkpoint-facts facts.json --audit-prefix prefix.json --audit-prefix-pin "$PREFIX_SHA256" \
  --dual-pending --replacement-approval replacement-approval.json \
  --replacement-approval-pin "$REPLACEMENT_APPROVAL_SHA256" --out "$trial"

# Independently review the request and save its printed Run SHA256.
python3 rollback.py run-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan journal-new-station --trial "$trial" --run "$RUN_SHA256" \
  --checkpoint "$checkpoint" --guest "$guest"

# Recompute the exact requested plan with the separately saved result pin.
python3 rollback.py check-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan journal-new-station --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256"
```

The clean-station arm starts from the **same exact stopped full-replay
checkpoint** as the resumed full arm. A non-clean connection on a discarded
copy checks that the proposed replacement ID has **no existing durable
session**; a clean connection alone could clear that session and is not an
absence check. The measured arm restores the unchanged checkpoint before it
uses the clean ID and never connects the old station. After the observation,
a separate restarted clone checks the original station's exact preserved queue
(initial station prefix plus full journal) without draining it in the measured
arm. The original auditor must resume, receive the complete ordered prefix and
journal for qualification, and its acknowledged queue must remain empty on
restart. Missing proof, a used replacement ID, unknown/mixed facts or missing
permission **STOP**. Closed measurements that fail an obligation **HOLD**.

Broker exit 0 is not permission to deploy. Use [separately approved app
readbacks](shared-app.md) bound to the same exact plan and backup to verify the
replacement station's saved setting and the original auditor's saved history.
Keep the old station's original state untouched. These host app tests are
separate from the native QNX delivery recording; the result does not claim
native app behavior, live fencing or an exactly-once guarantee.
