# Check two app-owned readbacks against the same QNX receipt

A passing [shared broker check](shared-topic.md) only shows what the consumers
received. It does not show which backend the station actually used or which rows
the auditor committed. Compare those two independent outcomes against the same
approved source receipt, requested recovery, checkpoint and broker result.

Use either a verified reconstructed lab broker receipt (**qnx-shared/1**) or
an [operator-owned stopped lab checkpoint receipt](stopped-checkpoint.md#check-both-apps-after-the-owned-backup)
(**qnx-shared/2**), one with a separately pinned [known audit backlog](stopped-checkpoint.md#preserve-a-known-pending-audit-queue)
(**qnx-shared/3**), or the opt-in [two known queues test](stopped-checkpoint.md#check-an-owned-backup-with-two-known-pending-queues)
(**qnx-shared/4**). Audit-backlog modes require the separately approved ordered
prefix as well as the new journal in the saved audit ledger. The exact requested
broker plan must pass; a held plan never opens app state or starts the apps.
Use independently approved closed app snapshots. For a qualified owned replacement,
use the replacement station's own snapshot and the original auditor's snapshot.
The app request binds the specific replacement approval, new and parked identities,
post-replay checkpoint, parked-queue witness, and actual delivered streams.
The original station is not asked to apply replacement deliveries. This proves
observed effects of recorded QNX deliveries in trusted host rehearsals, not
native apps or live consumers.

## Reproduce the sample from a clean checkout

Run this from the repository root. Python 3.10 or later is the only prerequisite.
It rechecks the original, separately pinned source, broker and app-owner receipts;
it does not start Git, SQLite, QNX or a network connection.

~~~sh
python3 examples/shared/readbacks.py
~~~

| Case on the same qualified broker receipt | Durable host observation | Decision |
| --- | --- | --- |
| Healthy | Git used D; auditor committed D, B, D | Qualified in rehearsal |
| Old station setup | Git used A despite receiving D | Hold at station commit 1 |
| Old audit schema | SQLite committed D, B; repeated D was omitted | Hold at audit commit 3 |

The command exits 0 when **all three known cases** reproduce, not because the
held alternatives are approved. Add **--case healthy**, **--case legacy-station**
or **--case legacy-audit** to return that case's actual decision code (0 or 2).
Missing or altered evidence exits 3.

To run fresh app processes instead of replaying the saved readbacks:

~~~sh
python3 examples/shared/readbacks.py --rerun
~~~

This explicitly trusted example needs the host's Git (with **init -b**) and
SQLite command-line program (with **-json**). It creates disposable file-only
Git remotes and databases, reuses the exact verified source and broker receipt,
and makes new app requests and observation pins. It cleans up its host files;
it does not need the SDK or boot a guest. No live MQTT clients run. The app
processes consume decoded deliveries from the QNX record, and the observer
queries the resulting persisted ref and database from separate processes.
You can use **--case** here too.

The bundled synthetic transcript was captured in isolated QNX 8.0.0 x86pc
guests with Mosquitto 2.1.4 at the source and 2.0.23 at the destination.
The requested post-replay clean station received D while the original durable
auditor received D, B, D. The source export, chosen broker receipt and three
host readback records are under **evidence/shared-app**. The original app
observations used stock Git and SQLite on a separate Mac host, **not native
QNX applications or live MQTT consumers**. They include approved readback
values and content hashes, not the working repositories, database files,
credentials or QNX images. The host rerun applies the same captured bytes;
it does not reproduce the original file hashes or attest a record's author.

## Find the reader shape without exposing saved values

If you do not know a field or table name, inspect only the closed synthetic
lab copies you explicitly name:

~~~sh
python3 rollback.py inspect-shared-app --station-state board.json --audit-state ledger.sqlite
~~~

Use either state flag or both. The command lists bounded JSON string-field
paths, a station text shape, or ordinary SQLite tables and columns with a
possible single `INTEGER PRIMARY KEY` order column. SQL row values, JSON
values, and text contents are not printed. It writes no state copies, runs no
app, and reports schema hints, not a new job or starting/expected values.
SQLite declared types are hints, not evidence of the stored row type or count.
Complex objects, arrays, unsupported identifier names and live SQLite/WAL
files are not an invitation to widen the reader. Use an approved closed export
or the manual observation exchange for incompatible inputs.

Need to confirm the broker handoff first? Use the **source export directory**
from the original capture, the **trial directory** for the exact requested
plan, and the three **independently saved hashes**: source receipt, reviewed run,
and captured result. Take the hashes from the capture operator or preserved
approval, not from files extracted from the bundle you are checking. The
[shared broker guide](shared-topic.md#run-your-own-release-check) shows where
they come from. You can check the archived broker inputs alone:

~~~sh
python3 rollback.py inspect-shared-app --record "$record" --trial "$trial" \
  --plan "$plan" --receipt "$SOURCE_SHA256" --run "$RUN_SHA256" --result "$RESULT_SHA256"
~~~

### Try the qualifying broker inputs from this checkout

Run this on the **host**, from the repository root. It only verifies the
bundle already described above; Python 3.10+ is enough. It opens no app state,
starts no app or QNX guest, and does not create an approval:

~~~sh
python3 rollback.py inspect-shared-app \
  --record evidence/shared-app/source --trial evidence/shared-app/broker \
  --plan journal-new-station \
  --receipt cad8492d251af6bb11ddf97ca42bde33cb276782c6c550694eb1ec67481b96b1 \
  --run 3a5e956ebf88946714e01df006a049bb2307752ccbca8f6f2a6685d3e5d9a15f \
  --result 98562410391c0080f6b82a4709e99c2a5b132d0efc9df1b39a0aa7567056e8c7
~~~

Expect **Verified broker evidence for the exact requested plan:
journal-new-station** and exit 0. These six inputs are pinned to the public
example used by [the saved app checks](../examples/shared/readbacks.py). They
do not approve your own files or any app execution. For your own rehearsal,
use the same arguments with the separately saved values from the owner of
your recording.

For your own recording, add the state flags to verify the broker before opening
the copies. Supply all six broker arguments together. A HOLD on the exact
plan does not inspect state or switch to a different plan. On a mismatch,
recheck the original handoff or run `check-shared` with those same arguments
for details. This is still an independent approval, not auto-approval of a
recording.

## Rehearse a supported app with one job file

Bring one already trusted standalone Python CLI (or two: one per role), two
closed lab state files, and the independent pins from a qualified broker
rehearsal. Use `rehearse-shared-app` to prepare one job, then explicitly approve
and run it. You do not have to hash the app files yourself, write two profile
files or separately assemble the two app receipt hashes.

Save one job file, for example:

~~~json
{
  "schema": "qnx-host-rehearsal-job/1",
  "station": {
    "read": {"kind": "json-field", "keys": ["current_room"]},
    "before": "art-6",
    "expected": "hall-9",
    "argv": ["assign", {"input": "payload"}, "--board", {"input": "state"}]
  },
  "audit": {
    "read": {"kind": "sqlite-rows", "table": "room_events", "column": "room", "order": "id"},
    "before": [],
    "argv": ["register", "--ledger", {"input": "state"}, {"input": "payload"}]
  }
}
~~~

Adapt the readers and fixed options to your own app's documented CLI. Declare
your **before** values and the independently required station result; neither
is inferred from what the app happens to do. The auditor must preserve the
ordered history in the independently approved broker policy. Each role must
use exactly one **state** token for its private copy and one **payload** token
for each verified delivery. The example represents a supported interface,
not a command to download or install a program.

Set the broker arguments from your independently saved approval and use a
fresh session folder outside that evidence. In Bash or Zsh:

~~~sh
rehearsal=(python3 rollback.py rehearse-shared-app
  --record "$record" --receipt "$SOURCE_SHA256" --trial "$trial"
  --plan "$plan" --run "$RUN_SHA256" --result "$RESULT_SHA256"
  --job job.json --session build/my-rehearsal
  --trusted-app ./your-app.py --station-state board.json --audit-state ledger.sqlite)
"${rehearsal[@]}" --prepare
~~~

Preparation does not launch either app. It shows the app path and hash, local
runtime hash, invocation, starting state and expected readbacks. Review the
local code and these values. If and only if you approve, copy the printed run
hash into the next command:

~~~sh
"${rehearsal[@]}" --approve-app-run "$APP_RUN_SHA256"
~~~

The second command rechecks the whole approval, starts only the explicitly
selected app on disposable state copies, and verifies the saved results.
Use **--station-app PATH --audit-app PATH** instead of **--trusted-app PATH**
when the roles use two different Python files. Pass those paths explicitly
on both calls. No file path or executable is taken from a receipt. Changed
code, arguments, expected readbacks, or starting files require a new approved
session. A broker hold is returned even if no job or app exists.

Exit **0** qualifies the requested plan only in this rehearsal, **2** means a
broker or application effect held, and **3** is a stop for incomplete or
unverifiable inputs. Once a session has a readback folder or receipt pins,
leave that folder untouched, even if the app stopped before sealing receipts.
To try again, run **--prepare** with a fresh **--session** and approve the new
run. If a host command times out, check that the reported role completes
synchronously before trying again. An approved trusted local app execution
may use `--app-timeout-seconds N` (1 to 30 seconds per invocation, default 10);
omit it during preparation or offline verification. A caught interruption
can leave a bounded `capture-interrupted.json` note. Neither that note nor an
existing receipt file is a verdict.
For a second opinion, preserve
the original broker pins, **approval/request.json**, **receipt-pins.json**, and the two
**readbacks**. After a completed pass or app-effect HOLD, the terminal prints
those locations and an offline **check-shared-app** command. Set `record` and
`trial` to the original broker evidence directories before running it. It does
not need the job, Python app source or working state. A broker HOLD or
incomplete STOP does not produce complete app receipts or this command.

This is a file-only rehearsal on an isolated POSIX host using recorded QNX
broker deliveries. It does not supervise live services or run native QNX
applications. The reviewed program is trusted code, not sandboxed by the tool.
Use the manual readback exchange below for other runtimes, dependent apps,
live state or unsupported readers.

## Use a built-in reader, no observer code needed

Use this for two **closed, private lab state files**. The station can be a
one-line UTF-8 text file, a string at an exact JSON object field, or a
single text value in SQLite. The auditor can be a closed SQLite ledger of
ordered text rows. The reader opens no real broker connection and does not
start, configure or send data to either app.

Create a readback profile such as the one below. Replace the baseline
placeholders with the SHA256s saved when the starting app files were
approved. Declare the independent starting and required station values, not
values copied from an observed failure. The audit expectation still comes
from the separately approved audit policy for this QNX receipt.

~~~json
{
  "schema": "qnx-readback-profile/1",
  "station": {
    "read": {"kind": "json-field", "keys": ["current", "door"]},
    "baseline": "separately approved SHA256 of the starting station file",
    "before": "door-01",
    "expected": "door-03"
  },
  "audit": {
    "read": {"kind": "sqlite-rows", "table": "events", "column": "route", "order": "id"},
    "baseline": "separately approved SHA256 of the starting audit file",
    "before": []
  }
}
~~~

Use **text** for a one-line station file (no normalization of spaces or
leading zeroes), or **sqlite-value** with the same table/column/order fields
as **sqlite-rows**, but exactly one row. SQLite table and column names must
be simple identifiers. The order column must be the table's single
**INTEGER PRIMARY KEY**; the selected values must be text. Only ordinary
tables are supported. The app reader takes a private, read-only snapshot
of a regular file no larger than 1 MiB. It stops on journals, WAL databases,
views, unordered rows, more than 32 rows, file changes during readback
or missing fields. SQLite mode needs Python's SQLite support with
**table_list**. It does not need the separate SQLite CLI or any custom SQL.
Use a lab copy or the app's existing closed export, not its running database.

From the same approved broker receipt:

~~~sh
python3 rollback.py shared-app-plan --record "$record" --receipt "$SOURCE_SHA256"   --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256"   --readback-profile readbacks.json --station-state board.json   --audit-state ledger.sqlite --out build/app-trial

# Review the pinned starting files, expected values and App Run SHA256.
python3 rollback.py capture-shared-app --record "$record" --receipt "$SOURCE_SHA256"   --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256"   --app-request build/app-trial/request.json --app-run "$APP_RUN_SHA256"   --readback-profile readbacks.json --station-state board.json   --audit-state ledger.sqlite --out build/app-readbacks
~~~

The capture command reads both starting files, then identifies each
recorded payload in order. In another terminal or in the app, apply that
payload through your **existing** lab app and close or commit its state.
Type **OBSERVE** only after the commit. The reader takes the readback at
that boundary and rereads both files after the final step. It does not
control the apps or verify that they actually consumed a payload at that
moment; the operator is responsible for that part of the rehearsal. The
two records are written only after the observations are complete. An
interrupted attempt needs new approved input copies and a new output
directory. No app is started and no profile command is executed.

Save the station and audit readback SHA256s from capture, then use
**check-shared-app** as below with **build/app-readbacks/station.json** and
**build/app-readbacks/audit.json**. The readable result names the first
bad commit and shows what was saved, what was expected, and what was
found after reopening. **--json** keeps the existing decision format.

## Optional: replay through a trusted local CLI without per-step input

Use this only inside an isolated host lab with private test data and an
already reviewed, standalone Python app that accepts exactly:

~~~text
your-app.py station|audit path-to-disposable-state one-recorded-payload
~~~

The app must perform a synchronous update and exit, leaving the state closed.
Both roles use this one entry point and the independently approved built-in
readback profile. The runner accepts simple positional tokens: 1 to 64 ASCII
letters, numbers, periods, underscores or hyphens, starting with a letter or
number. An unsupported payload stops; it is not rewritten. Apps without this
CLI convention, with additional dependencies or endpoints, or with a persistent
process may need a **small trusted launcher** or the manual path above. This
is not a general app installer or a sandbox. Review the source and isolate the
host; never run unknown code or use production endpoints, secrets or files.

With the usual approved broker, state and readback inputs:

~~~sh
python3 rollback.py shared-app-plan --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256" \
  --readback-profile readbacks.json --station-state board.json \
  --audit-state ledger.sqlite --trusted-app ./your-app.py \
  --trusted-app-sha256 "$APP_SHA256" --out build/app-trial

# Independently check the source pin, approved baselines, expected state,
# and App Run SHA256 once. Then supply the same local entry point:
python3 rollback.py capture-shared-app --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256" \
  --app-request build/app-trial/request.json --app-run "$APP_RUN_SHA256" \
  --readback-profile readbacks.json --station-state board.json \
  --audit-state ledger.sqlite --trusted-app ./your-app.py --out build/app-readbacks
~~~

There are no **OBSERVE** prompts in this mode. The tool copies both closed
app states and the pinned source into private scratch, starts the pinned
local interpreter with fixed arguments and no shell, and delivers the
recorded updates in order for each role. It uses a restricted environment,
no stdin and a ten-second timeout per command. Nothing in a receipt supplies
an executable, command string or path. The original state files and entry
point must remain unchanged. The recorded outputs are readback receipts,
not the working files.

For each step, the tool independently reopens the saved state using the
approved reader. It then checks both final states after reopening. A command
returning 0 is not a commit proof: a wrong saved value still holds. A failed
or timed-out command, missing state, different approvals or incomplete
observation stops without sealing readback receipts. A held broker receipt
never launches either app. The separate **check-shared-app** call verifies
the two saved receipts without reading the entry point or executing apps.
This is a host replay of previously captured QNX deliveries, not live
MQTT, native QNX application execution or proof of exactly-once effects.

## Match an existing local CLI without writing a launcher

If the reviewed standalone Python app uses different subcommands or arguments,
optionally save a small role-specific invocation profile. The app does not
change. For example, for an app that takes
**choose --catalog=FILE --section ITEM** and **record ITEM --ledger FILE**:

~~~json
{
  "schema": "qnx-host-invocation-profile/1",
  "station": ["choose", {"input": "state", "equals": "--catalog"}, "--section", {"input": "payload"}],
  "audit": ["record", {"input": "payload"}, "--ledger", {"input": "state"}]
}
~~~

Add **--invocation-profile invocation.json --invocation-profile-sha256
"$INVOCATION_SHA256"** to the earlier **shared-app-plan** command. Calculate
and save the SHA256 from the reviewed file before the run. Read the resulting
request: its app run binds the fixed app and local interpreter, the argument
profile hash, the approved initial state and expected readbacks, and the
requested broker result. Add **--invocation-profile invocation.json** to the
earlier **capture-shared-app** command. Approve once; there is no new prompt
on each update. Any later byte change needs a new approved plan. Offline
**check-shared-app** needs neither the invocation file nor the app.

Each role takes 2 to 16 ordered arguments. A string is a fixed short word,
option name or option terminator (**--**). An object fills exactly one token.
Use **{"input":"state"}** once for the generated scratch file and
**{"input":"payload"}** once for a short approved broker delivery. An optional
**equals** option name places a value in one argument such as **--catalog=FILE**.
No arbitrary paths, environment substitutions, command fragments or shell
syntax can be supplied through the profile. Nothing from records is used as
a program, flag, interpreter option or path. The actual approved Python code
must still be trusted; the runner is not a security sandbox.

The profile does not support other runtimes, existing running services,
applications needing multiple inputs or dependencies, live databases or
native QNX app tests. Keep using the observed manual replay or the readback
exchange for incompatible workflows.

### When station and audit are different apps

Keep the same pinned invocation and readback profiles, but replace the shared
**--trusted-app** and **--trusted-app-sha256** on planning with explicit files
and independent pins for both roles: **--station-app**, **--station-app-sha256**,
**--audit-app**, **--audit-app-sha256**. Each must be an already trusted,
standalone local Python file. The generated request binds each file's hash to
its role, the shared local interpreter hash and the argument profile hash.

On capture replace **--trusted-app** with **--station-app** and **--audit-app**.
Use the reviewed profile with the two role-specific argument lists, just as
above. The broker decision is checked first. Missing, mismatched or swapped
app sources and changed invocation profiles stop before reading either
starting state file or launching either app. Do not mix shared and separate app flags. Both choices use private
state copies and the same separate offline readback check.

## Use your own observer for other applications

If your app uses a different database, requires filters or an API to read
its state, or cannot expose a closed file, use the existing independently
pinned observation exchange below. Do not patch the built-in reader to
accept opaque commands, live databases or arbitrary SQL.

Use only an isolated lab with a trusted recorder and app-owner observers.
This is a **readback interchange**, not an app launcher, a signature or a
replacement for the existing broker check. Keep actual state files and query
credentials private. Export the smallest already approved values revealing the
needed outcome, such as a resolved local reference and ordered synthetic audit
payloads. Do not include production data.

1. Verify that the particular shared recovery was qualified. Preserve source,
   run and result pins independently as in the broker guide. Provide a separate
   app policy in JSON with these fields:

~~~json
{
  "station": {
    "observer": "SHA256 of the trusted station observer and version identity",
    "baseline": "SHA256 of the station's approved starting snapshot",
    "before": "previous independently observed operational value",
    "expected": "approved operational value for each commit"
  },
  "audit": {
    "observer": "SHA256 of the trusted audit observer and version identity",
    "baseline": "SHA256 of the auditor's approved starting snapshot",
    "before": []
  }
}
~~~

Every SHA256 description must be replaced with a 64-character
lowercase hex digest. A read-only check can scope its data to the approved audit
window and use an empty list for its starting point. A nonempty prefix must be
separately approved. The exact settled sequence comes from the already approved
audit policy and publisher journal; it is not estimated from the observer's
output. Reject a request if your application cannot observe a durable commit and
reopen its state.

~~~sh
python3 rollback.py shared-app-plan --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256" \
  --policy app-requirements.json --out build/app-trial --json
~~~

2. Save the approved **app_run** and inspect the emitted role-specific steps.
   In private scratch, the operator's two existing consumers or adapters apply
   those recorded payloads to their approved starting snapshots. Independently
   query each effect with the chosen read-only observer, before the first
   delivery, after each actual committed step and after reopening. A zero exit
   or transport acknowledgement is not a substitute for inspecting persisted
   state. The station's effect is a short printable value. The audit's effect
   is an ordered array that includes every committed item in the approved
   window, in order and with repeats. Compare full prefixes rather than a final
   count alone.

   Export one data object per observer. Use fields **schema** (literal
   **qnx-shared-app/1**), **run** (the verified **app_run**), **role** (either
   **station** or **audit**), **observer** (its approved digest), and **samples**
   (array in the exact emitted order). Each sample has **step** (the emitted
   checkpoint ID), **snapshot** (digest of the app state that observer examined)
   and **value** (the returned value or list). Canonical JSON for receipts is
   Python's **json.dumps(record, sort_keys=True, separators=(",", ":"),
   allow_nan=False)** followed by a newline, encoded as UTF-8. Independently
   retain each observer's original export digest. Do not recalculate pins for
   a file you are trying to verify.

3. Verify the combined result offline. No app code runs here:

~~~sh
python3 rollback.py check-shared-app --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256" \
  --app-request build/app-trial/request.json --app-run "$APP_RUN_SHA256" \
  --station station-readbacks.json --station-receipt "$STATION_READBACK_SHA256" \
  --audit audit-readbacks.json --audit-receipt "$AUDIT_READBACK_SHA256"
~~~

**0** means the requested broker plan and both complete app readbacks meet
their approved requirements. **2** means the broker or a complete saved-effect
check held. A broker hold prevents even preparing this observation request.
**3** means a prerequisite or trustworthy result is missing: for example mixed
receipt, mismatched baseline, partial readback, contradictory observation or
unexplained change after reopening. No app result can override a held broker
plan, and no alternative is substituted.

A careful manual query of the same checkout and audit database can detect the
same mistakes. The added use is one fail-closed release decision bound to two
readback receipts, so an offline reviewer does not need the real app state
files, app credentials or live network access. The capture remains a trusted
operator action: the tool cannot prove which program produced a dishonest
export, that a real process acted exactly once, that QNX-native applications ran,
that concurrent activity is safe, or that the lab result authorizes deployment.
