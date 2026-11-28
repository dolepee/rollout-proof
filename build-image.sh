#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

image="$PWD/build/qemu"
target="$PWD/build/target"
if [[ -n "${ROLLOUT_MQTT_BROKERS:-}" ]]; then
    image="$PWD/build/qemu-mqtt"
    target="$PWD/build/target-mqtt"
fi
mkdir -p "$image/local/snippets"
bash build-qnx.sh "$target"
checkout_commit="$(git rev-parse --verify HEAD 2>/dev/null || true)"
source_commit="${ROLLOUT_SOURCE_COMMIT:-$checkout_commit}"
if [[ ! "$source_commit" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'Build from a Git checkout or set ROLLOUT_SOURCE_COMMIT to the archived source commit.\n' >&2
    exit 1
fi
if [[ -n "$checkout_commit" ]] && [[ "$source_commit" != "$checkout_commit" || -n "$(git status --porcelain)" ]]; then
    printf 'Build a clean checkout of the stated source commit.\n' >&2
    exit 1
fi
python3 - "$source_commit" "$target" > "$image/provenance.json" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import sys

target = Path(sys.argv[2])
provenance = {
    "schema": 2,
    "source_commit": sys.argv[1],
    "checker_sha256": sha256((target / "bin/rollout-proof").read_bytes()).hexdigest(),
    "manifests_sha256": {path.stem: sha256(path.read_bytes()).hexdigest()
                         for path in sorted((target / "workloads").glob("*.conf"))},
}
if (target / "bin/rollout-mqtt").exists():
    provenance["broker_sha256"] = [sha256((target / f"bin/mosquitto-v{version}").read_bytes()).hexdigest()
                                   for version in (1, 2)]
print(json.dumps(provenance, separators=(",", ":")))
PY
cat > "$image/autorun.sh" <<'SH'
#!/bin/sh
base=/system/rollout-proof
checker=$base/bin/rollout-proof
if ! IFS= read -r provenance < "$base/provenance.json"; then
    printf 'ROLLOUT_QEMU_STATUS=1\n'
    exit 1
fi
printf 'ROLLOUT_PROVENANCE=%s\n' "$provenance"
if ! actual_hash=$("$base/bin/verify-sha" dgst -sha256 "$checker"); then
    printf 'ROLLOUT_QEMU_STATUS=1\n'
    exit 1
fi
printf 'ROLLOUT_CHECKER_SHA256=%s\n' "${actual_hash##* }"
printf 'ROLLOUT_PLAN_BEGIN=parcel\n'
"$checker" plan "$base/workloads/parcel.conf"
parcel=$?
printf 'ROLLOUT_PLAN_END=parcel:%s\n' "$parcel"
printf 'ROLLOUT_PLAN_BEGIN=spooler\n'
"$checker" plan "$base/workloads/spooler.conf"
spooler=$?
printf 'ROLLOUT_PLAN_END=spooler:%s\n' "$spooler"
printf 'ROLLOUT_REPLAY_BEGIN=spooler\n'
"$checker" verify "$base/workloads/spooler.conf" rollback writer reader indexer
replay=$?
printf 'ROLLOUT_REPLAY_END=spooler:%s\n' "$replay"
printf 'ROLLOUT_REPLAY_BEGIN=live\n'
ROLLOUT_SCRATCH=/data "$checker" verify "$base/workloads/live.conf" upgrade handoff activate recover
live=$?
printf 'ROLLOUT_REPLAY_END=live:%s\n' "$live"
printf 'ROLLOUT_REPLAY_BEGIN=live-broken\n'
ROLLOUT_SCRATCH=/data "$checker" verify "$base/workloads/live-broken.conf" upgrade handoff activate recover
broken=$?
printf 'ROLLOUT_REPLAY_END=live-broken:%s\n' "$broken"
printf 'ROLLOUT_PLAN_BEGIN=watchdog\n'
"$checker" plan "$base/workloads/watchdog.conf"
watchdog=$?
printf 'ROLLOUT_PLAN_END=watchdog:%s\n' "$watchdog"
mqtt=2
if [ -x "$base/bin/rollout-mqtt" ]; then
    if ! ifconfig lo0 inet 127.0.0.1 up; then
        printf 'ROLLOUT_QEMU_STATUS=1\n'
        exit 1
    fi
    printf 'ROLLOUT_PLAN_BEGIN=mqtt\n'
    ROLLOUT_SCRATCH=/data "$checker" plan "$base/workloads/mqtt.conf"
    mqtt=$?
    printf 'ROLLOUT_PLAN_END=mqtt:%s\n' "$mqtt"
    log_mqtt_gate() (
        gate_events=$(ROLLOUT_SCRATCH=/data "$checker" gate "$base/workloads/mqtt.conf" "$@")
        gate_status=$?
        gate_decision=$(printf '%s\n' "$gate_events" | tail -n 1)
        printf 'ROLLOUT_MQTT_GATE_%s=%s:%s\n' "$1" "$gate_status" "$gate_decision"
        exit "$gate_status"
    )
    log_mqtt_gate upgrade broker subscriber
    mqtt_upgrade=$?
    log_mqtt_gate rollback
    mqtt_rollback=$?
    if [ "$mqtt_upgrade" -ne 0 ] || [ "$mqtt_rollback" -ne 2 ]; then
        printf 'ROLLOUT_QEMU_STATUS=1\n'
        exit 1
    fi
fi
printf 'ROLLOUT_PLAN_BEGIN=pipeline\n'
"$checker" plan "$base/workloads/pipeline.conf"
pipeline=$?
printf 'ROLLOUT_PLAN_END=pipeline:%s\n' "$pipeline"
printf 'ROLLOUT_PLAN_BEGIN=pipeline-unsafe\n'
"$checker" plan "$base/workloads/pipeline-unsafe.conf"
unsafe=$?
printf 'ROLLOUT_PLAN_END=pipeline-unsafe:%s\n' "$unsafe"
if [ "$parcel" -eq 0 ] && [ "$spooler" -eq 2 ] && [ "$replay" -eq 2 ] &&
   [ "$live" -eq 0 ] && [ "$broken" -eq 2 ] && [ "$watchdog" -eq 0 ] &&
   [ "$pipeline" -eq 3 ] && [ "$unsafe" -eq 3 ] && [ "$mqtt" -eq 2 ]; then
    printf 'ROLLOUT_QEMU_STATUS=0\n'
else
    printf 'ROLLOUT_QEMU_STATUS=1\n'
fi
SH

{
    printf '[perms=755] bin/rollout-rehearsal=%s/autorun.sh\n' "$image"
    printf '[perms=644] rollout-proof/provenance.json=%s/provenance.json\n' "$image"
    printf '[perms=755] rollout-proof/bin/verify-sha=%s/x86_64/usr/bin/openssl\n' "$QNX_TARGET"
    for binary in "$target"/bin/*; do
        printf '[perms=755] rollout-proof/bin/%s=%s\n' "${binary##*/}" "$binary"
    done
    for manifest in "$target"/workloads/*.conf; do
        printf '[perms=644] rollout-proof/workloads/%s=%s\n' "${manifest##*/}" "$manifest"
    done
} > "$image/local/snippets/system_files.custom"
printf '%s\n' '/system/bin/rollout-rehearsal &' > "$image/local/snippets/post_start.custom"
sha256sum "$target/bin/rollout-proof" > "$PWD/build/checker.sha256"
cd "$image"
mkqnximage --type=qemu --arch=x86_64 --cpu=1 --ram=1G --hostname=rollout-proof --noprompt --force --build
test -s output/ifs.bin
test -s output/disk-qemu.vmdk
test -s output/disk-qemu
