# Can both consumers use the same recovered topic?

A fixed station must receive only the approved current route. A second client,
an auditor, must receive every acknowledged route change in the approved window
through its existing durable subscription. They listen to **the same exact
topic**. These are different obligations. A station-only qualification does not
qualify the auditor.

| Native recovery checked after restart | Fixed station | Durable auditor | Shared decision in the recorded case |
| --- | --- | --- | --- |
| Resume both after full journal | B then C | B then C | Hold: station received obsolete B |
| Resume both after compacting the station topic | C | C | Hold: auditor lost B |
| Full journal, then a permitted new clean station | C | B then C | Qualified for that plan only |

All three finished with the same correct retained settings. The third plan
uses the exact same stopped full-replay checkpoint as the first. The original
station is not reconnected in that arm. Its old queue would still deliver B then
C; the check verifies it on a separate clone, not by clearing or reconnecting
the original session in the recovered instance. If the operator cannot keep
that station disconnected, do not allow replacement.

This does not mean full or compact replay always fails. If the window contains
just one C, both durable plans can meet both obligations. A current, stale, current
sequence can also fool a first-and-last check; inspect the complete sequence.

## Verify the recorded decision offline

Run these commands from the checkout. The evidence needs no QNX image, SDK or
network. The SHA256s are the separately saved values for this specific lab
capture, not digests calculated from the files under review.

~~~sh
source_pin=f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436
run=af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb
result=09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12
python3 rollback.py check-shared --record evidence/shared/source --receipt "$source_pin" \
  --plan session-latest --trial evidence/shared/trial --run "$run" --result "$result"
# HOLD (2). The new station plan separately met both obligations. No plan is substituted.
~~~

Add **--json** for client IDs, journal/checkpoint digests and ordered deliveries.
**qualified** refers only to the requested plan. **qualified_alternatives** is
information, not approval. Altering the plan label on one capture stops with
exit 3.

## Run your own release check

1. Prepare private, legally available [QNX lab images and a verified publisher
   export](observed-publisher.md). When **observe** finishes, save its printed
   **Source receipt SHA256** separately and set **record** to its output
   directory. If you already have a **gate** recording, use the extraction
   below with the **Gate receipt SHA256** saved at capture. Never trust a fresh
   digest of a file you are trying to verify. Review the broker and image
   hashes before starting.
2. Independently declare the [station policy](../examples/shared/station.json)
   and [audit policy](../examples/shared/audit.json). Both must identify the same
   gateway, release, base, tip and exact topic as the source. The station's
   **current** must match its nonempty release requirement. The audit **history**
   lists the independently required ordered payloads, including repetitions.
   Neither approval is inferred from broker state. A difference between the
   approved history and the sealed source journal stops preparation to resolve
   the conflicting records. All persistent identities must differ and cannot
   use the lab's namespace of 10 lowercase hexadecimal characters.
3. Choose one requested plan. To prevent replacing the station, set
   **reconnect** to **resume-required**, **replacement_id** to **null** and
   **old_stays_offline** to **false**. To permit the bounded replacement
   experiment, set **new-clean-allowed**, name a separate clean client and
   attest **old_stays_offline: true**. This is not enforced on real devices.
   No replacement is tested when it is not expressly allowed.

**Starting from a gate recording?** Set **GATE_SHA256** to the independently
saved gate receipt from capture. Verify those exact **gate.json** bytes
before extracting the source pin, then verify the export itself:

~~~sh
gate_dir=build/your-gate
if SOURCE_SHA256=$(python3 - "$gate_dir/gate.json" "${GATE_SHA256:?Use the saved gate receipt}" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

raw = Path(sys.argv[1]).read_bytes()
if hashlib.sha256(raw).hexdigest() != sys.argv[2]:
    sys.exit("STOP: Gate receipt does not match gate.json")
source = json.loads(raw).get("source")
if not isinstance(source, str) or not re.fullmatch("[0-9a-f]{64}", source):
    sys.exit("STOP: No valid source receipt in gate.json")
print(source)
PY
) && python3 rollback.py verify-source --record "$gate_dir/export" --receipt "$SOURCE_SHA256"; then
  record="$gate_dir/export"
else
  unset SOURCE_SHA256 record
fi
~~~

Once the source is verified, use its saved pin and record path:

~~~sh
plan=session-journal
# Set record to the source capture directory or the verified gate export above.
: "${record:?Use the verified source directory}" "${SOURCE_SHA256:?Use its saved source receipt}"
trial=build/your-shared-trial
python3 rollback.py shared-plan --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --station your-station.json --audit your-audit.json --out "$trial"

# Inspect the request, plan and source. Use the independently reviewed Run SHA256.
python3 rollback.py run-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --guest build/destination-guest

# Keep source, run and result pins together outside the evidence directory.
python3 rollback.py check-shared --record "$record" --receipt "$SOURCE_SHA256" \
  --plan "$plan" --trial "$trial" --run "$RUN_SHA256" --result "$RESULT_SHA256"
~~~

Only **run-shared** boots a lab guest. Its text result identifies a fresh
native capture; **check-shared** identifies an offline recomputation. Their
JSON decision is the same. None of these commands executes a program named
in a policy or recording. Never reuse a partially run trial.
Testing an alternative as the requested plan requires a new approval and trial.

* **0**: the exact requested plan met both obligations in this lab. This is
  not release or deployment authorization.
* **2**: complete evidence disqualified the requested plan. If no tested plan
  qualifies, the result says so. A missing journal entry intentionally omitted by
  compact replay is a complete, observed history failure.
* **3**: the result is unavailable, for example a conflicting policy, missing
  checkpoint, unknown session or partial or mixed recording. The check does not
  infer success or failure from silently missing data.

## Already have your own stopped QNX lab backup?

Use the [pinned checkpoint path](stopped-checkpoint.md) instead of reconstructing an empty queue. It tests a copied Mosquitto 2.0.23 lab checkpoint with both original clients, not an arbitrary broker database or a new clean station.
The stopped-checkpoint record alone proves deliveries only. A qualifying
requested plan can be used for a separate [paired host app readback](stopped-checkpoint.md#check-both-apps-after-the-owned-backup).

## When this is worth using

Use the check when a fixed client may act on any delivered setting and another
client needs each transition. By design it does not claim that these
requirements are universal. If the station can safely ignore obsolete deliveries
before applying them, unmodified full replay plus that application guard can be
simpler. If an independently authoritative journal supplies the audit history,
an auditor may not need a resumed MQTT session at all. A competent manual check
using two correctly identified subscribers can detect the same gap. The tool
ties that decision to a repeatable checkpoint, journal, exact client policies and
offline receipt.

The source and destination use native Mosquitto in isolated QNX guests. The
destination recreates a synthetic baseline and confirms both initial queues
empty in a clone. It does not import real client state, arbitrary production
data or enrol actual applications. The shared topic must be seeded and have
1 to 16 nonempty retained QoS 1 writes, no deletion. The original subscriptions
resume without a new subscription; the permitted replacement observes one
retained value only after replay closes. The tool checks ordered **logical**
deliveries and distinguishes retries; this is not an exactly-once audit, a
concurrent rollout test, persisted application-state proof or longer-term
guarantee. Trust the isolated recorder and pin its outputs independently.
