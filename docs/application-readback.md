# Did the application save the right settings?

Use this check when a returning subscriber updates **one file** and your team already knows how to read the effective settings back. It is an optional second gate. The first [returning client gate](returning-client.md) still decides whether the broker delivered the right data, in order, on the same subscription.

## Check two recordings offline

Both use the **same** verified QNX gate and the same approved target, `head-C,en`. The printer receives the correct route. The application updates only that route; its language comes from a local cache. Checking the broker's retained `desk/lang` says nothing about whether this client saved it.

| Initial application file | Full journal | Latest route only | Logical restore |
| --- | --- | --- | --- |
| A, English | B then C, hold despite correct final file | C and English, qualifies | No session, no app input |
| A, French | B then C, still French, hold | C but still French, hold | No session, no app input |

The MQTT broker and subscriber ran on QNX 8 in disposable guests. The [INI reader and writer](../examples/publisher/station-check.py) ran separately on the **host**, replaying just the recorded subscriber payloads. This does not attest that a printer ran on QNX.

Run from the repository root with Python 3.10+. The commands neither boot a guest nor invoke the application. Keep each receipt independently of the files you verify.

```sh
gate=4b4133fbb5743a2769cee2532f91590cd2a13d50d34e67af5d63a25e1a482379

python3 rollback.py check-app --plan session-latest --record evidence/return/empty --receipt "$gate" \
  --trial evidence/app/stale \
  --run ad526377bcc9dfcbf1492e497400f1e8afdd52b274fbcdbcb169123a6c6fbc3d \
  --result d7f107850ad40104c4acc6f51d6a39e50b2693484e2977ab25350f69e4282be2
# HOLD, exit 2. Delivery passes. The saved output does not.

python3 rollback.py check-app --plan session-latest --record evidence/return/empty --receipt "$gate" \
  --trial evidence/app/current \
  --run b62e0a7576cf48e5cdaad68f23d71e9145bd9aad9ada6694413bc435c936f55f \
  --result f66c77c3e1748204edfa2431e18751513a26a9422b7130d3dbd261982779af2f
# QUALIFIED IN REHEARSAL, exit 0.
```

`--json` includes each plan's delivery verdict, saved output hashes, mismatch positions (starting at 1) and whether the last output matched. A later success cannot excuse a wrong earlier output. An app match cannot override a failed delivery. No session means no application replay for that plan, not a successful empty run.

## Try a different cache

Use only disposable, non-sensitive state. The trial stores actual application readbacks in hex and recorded MQTT values in plain text. **Review the driver before launching it.** The driver is ordinary Python, not sandboxed. Rollout Proof never loads code named in a recording. No broker credentials, live devices or production files are needed.

1. Make a private temporary directory. Choose the initial file and required result independently. These shell examples assume a Unix host.

```sh
lab=$(mktemp -d)
gate=4b4133fbb5743a2769cee2532f91590cd2a13d50d34e67af5d63a25e1a482379
driver=examples/publisher/station-check.py
printf '[station]\nroute=head-A\nlang=fr\n' > "$lab/station.ini"
printf 'head-A,fr\n' > "$lab/before"
printf 'head-C,en\n' > "$lab/expected"
python3 rollback.py app-plan --record evidence/return/empty --receipt "$gate" --plan session-latest \
  --version station.1 --application "$driver" --driver "$driver" --check "$driver" \
  --cache "$lab/station.ini" --before "$lab/before" --expected "$lab/expected" --out "$lab/trial"
```

2. Check the displayed gate, topic, application version and fingerprints against your own inputs. All three code roles are in the same file **only in this example**. Save the printed run digest outside the trial. It covers the policy, gate, requested plan, all tested payloads and a fresh nonce. Launch only your own reviewed driver, explicitly.

```sh
# Set RUN to the reviewed Run SHA256 from step 1.
PYTHONPATH=. python3 "$driver" "$lab/trial" "${RUN:?set reviewed run digest}" "$lab/station.ini"
```

3. Save the driver's result digest separately. Use the original digests, not values regenerated from an edited trial.

```sh
# Set RESULT to the Result SHA256 from step 2.
python3 rollback.py check-app --record evidence/return/empty --receipt "$gate" --plan session-latest \
  --trial "$lab/trial" --run "$RUN" --result "${RESULT:?set saved result digest}"
```

Expect HOLD. For the other case, start again with a fresh directory, changing `fr` to `en` in the **two starting files**. Leave the target unchanged. Use a new run and result digest.

## Connect an existing read-only check

Bring a verified `qnx-return/2` gate, your own application version and artifact, a copy of one initial file, the read-only checker, and a short operator driver. Each is a regular file you choose explicitly. For `--before` and `--expected`, provide the exact bytes your independent policy requires from the checker, including any final newline. Never derive the target from the run you are testing.

Your trusted driver calls [observe](../recovery/effect.py) itself:

```python
from recovery.effect import observe

result = observe(trial, run_sha256, application=app_artifact, driver=__file__,
                 check=checker_artifact, cache=seed_file, apply=commit, inspect=read_only)
print(result)
```

* `commit(state_path, payload_bytes)` passes the actual delivered value to the existing application. Commit synchronously to the supplied private state copy, close it, and return `None`. Never treat the payload as executable input. Raise on failure.
* `read_only(state_path)` reopens that file and returns deterministic, nonempty bytes. Reject malformed application data in your checker. Do not infer success from an acknowledgement, a log or a process exit code. The driver must actually use the artifacts it declares.
* Each plan starts from an identical copy. The recorder checks the baseline, every applied payload and a final reopen. It reads twice at each step and checks file stability. Inputs and observations are chained to the particular plan, position, event and run. The verifier independently rechecks the broker gate and recomputes mismatches.
* Use one closed file of at most 1 MiB. No sidecars or background writers. Code artifacts are limited to 64 MiB each. Each readback is 1 to 4,096 bytes. Use a bounded local checker. Drivers are trusted to stop on their own errors and impose appropriate timeouts.
* A valid stale **value** is a HOLD. Missing or inconsistent evidence, a reused result from another run, mismatched approval or a missing delivery record is a STOP (exit 3 from the verifier). A failed driver has no usable result. Start a new trial.

This is a deterministic file replay, not timing, live transport, hardware, crash durability, or an arbitrary application runner. The program verifies fingerprints and consistency, not the operator's identity, unlisted dependencies or truthfulness of their checker. A direct query can find the same stale value. The additional value is comparing recovery plans from the same starting state and keeping the evidence together.
