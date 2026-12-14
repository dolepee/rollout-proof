# Check two app-owned readbacks against the same QNX receipt

A passing [shared broker check](shared-topic.md) only shows what the consumers
received. It does not show which backend the station actually used or which rows
the auditor committed. Compare those two independent outcomes against the same
approved source receipt, requested recovery, checkpoint and broker result.

Use either a verified reconstructed lab broker receipt (**qnx-shared/1**) or
an [operator-owned stopped lab checkpoint receipt](stopped-checkpoint.md#check-both-apps-after-the-owned-backup)
(**qnx-shared/2**). An imported receipt must qualify the exact owner-requested
plan with both original subscriptions; a held plan never prepares app
observations. The paired app request also pins the original backup, native
post-replay checkpoint, starting queues, and identities. The app snapshots
are approved independently. This proves observed effects of recorded QNX
deliveries in trusted host rehearsals, not native apps or live consumers.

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

## Check your own applications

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
