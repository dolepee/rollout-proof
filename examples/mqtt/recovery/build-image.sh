#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$script_dir/../../.." && pwd)"
: "${QNX_TARGET:?Source the licensed QNX SDP 8.0 environment.}"
suite_bins="$(cd "${1:-$repo/build/target-mqtt/bin}" && pwd)"
image="$repo/build/qemu-mqtt-recovery"
adapter="$image/rollout-mqtt-recovery"

mkdir -p "$image/local/snippets"
for name in rollout-proof mosquitto-v1 mosquitto-v2; do
    if [[ ! -x "$suite_bins/$name" ]]; then
        printf 'Build the MQTT suite first. Missing %s\n' "$suite_bins/$name" >&2
        exit 1
    fi
done
qcc -Vgcc_ntox86_64 -D_QNX_SOURCE -std=c11 -Wall -Wextra -Werror -O2 \
    -I "$repo/src" "$repo/src/trial.c" "$script_dir/mqtt-recovery.c" "$repo/src/process.c" \
    -lsocket -o "$adapter"
{
    printf '[perms=755] bin/rollout-mqtt-recovery-run=%s/autorun.sh\n' "$script_dir"
    printf '[perms=755] rollout-proof/bin/verify-sha=%s/x86_64/usr/bin/openssl\n' "$QNX_TARGET"
    printf '[perms=755] rollout-proof/bin/rollout-mqtt-recovery=%s\n' "$adapter"
    for name in rollout-proof mosquitto-v1 mosquitto-v2; do
        printf '[perms=755] rollout-proof/bin/%s=%s/%s\n' "$name" "$suite_bins" "$name"
    done
    printf '[perms=644] rollout-proof/workloads/mqtt-recovery.conf=%s/mqtt-recovery.conf\n' "$script_dir"
} > "$image/local/snippets/system_files.custom"
printf '%s\n' '/system/bin/rollout-mqtt-recovery-run &' > "$image/local/snippets/post_start.custom"
cd "$image"
mkqnximage --type=qemu --arch=x86_64 --cpu=1 --ram=1G --hostname=rollout-mqtt-recovery --noprompt --force --build
sha256sum rollout-mqtt-recovery > output/evidence.adapter.sha256
