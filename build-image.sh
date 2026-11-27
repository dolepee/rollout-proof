#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

image="$PWD/build/qemu"
target="$PWD/build/target"
mkdir -p "$image/local/snippets"
bash build-qnx.sh "$target"
cat > "$image/autorun.sh" <<'SH'
#!/bin/sh
base=/system/rollout-proof
checker=$base/bin/rollout-proof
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
if [ "$parcel" -eq 0 ] && [ "$spooler" -eq 2 ] && [ "$replay" -eq 2 ]; then
    printf 'ROLLOUT_QEMU_STATUS=0\n'
else
    printf 'ROLLOUT_QEMU_STATUS=1\n'
fi
SH

{
    printf '[perms=755] bin/rollout-rehearsal=%s/autorun.sh\n' "$image"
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
