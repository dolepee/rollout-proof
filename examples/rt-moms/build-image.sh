#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$script_dir/../.." && pwd)"
: "${QNX_TARGET:?Source the licensed QNX SDP 8.0 environment.}"
if [[ $# -lt 2 || $# -gt 3 ]]; then
    printf 'Usage: %s STAGED_SOURCES UPSTREAM_PI_IMAGE [CHECKER]\n' "$0" >&2
    exit 1
fi
sources="$(cd "$1" && pwd)"
pi_image="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
checker="${3:-$repo/build/target/bin/rollout-proof}"
checker="$(cd "$(dirname "$checker")" && pwd)/$(basename "$checker")"
test -x "$checker"
image="$repo/build/qemu-rt-moms"
cmp "$script_dir/revisions.txt" "$sources/revisions.txt"

printf '%s  %s\n' '3a93b2e2e4664a09e4934e7ae327d408487f79b630f389406289977d161bd023' "$pi_image" |
    sha256sum -c
mkdir -p "$image/local/snippets" "$image/recording"
dumpifs -b -d "$image/recording" -f Chen2020_c1_T25_discharge.bin -f r1_voltage.bin "$pi_image"
test -s "$image/recording/Chen2020_c1_T25_discharge.bin"
test -s "$image/recording/r1_voltage.bin"

for version in 2 3; do
    source_dir="$image/v$version"
    mkdir -p "$source_dir"
    cp -R "$sources/v$version/RT-MOMS" "$source_dir/"
    make -C "$source_dir/RT-MOMS/app" -B -j3 TARGET=x86_64 all
done
qcc -Vgcc_ntox86_64 -std=c11 -Wall -Wextra -Werror -O2 "$script_dir/probe.c" -o "$image/probe"
{
    printf '[perms=755] bin/rt-moms-run=%s/autorun.sh\n' "$script_dir"
    printf '[perms=755] rt-moms/adapter=%s/adapter.sh\n' "$script_dir"
    printf '[perms=755] rt-moms/bin/verify-sha=%s/x86_64/usr/bin/openssl\n' "$QNX_TARGET"
    printf '[perms=755] rt-moms/bin/rollout-proof=%s\n' "$checker"
    printf '[perms=755] rt-moms/bin/probe=%s/probe\n' "$image"
    printf '[perms=644] rt-moms/revisions.txt=%s/revisions.txt\n' "$script_dir"
    for name in common.sh online.conf coordinated.conf; do
        printf '[perms=644] rt-moms/%s=%s/%s\n' "$name" "$script_dir" "$name"
    done
    for version in 2 3; do
        for name in sortmed-client sortmed-server test_shared_memory test_protocol test_median test_mergesort test_sensor test_block_loader test_kpi; do
            printf '[perms=755] rt-moms/bin/v%s/%s=%s/v%s/RT-MOMS/app/%s\n' "$version" "$name" "$image" "$version" "$name"
        done
    done
    for name in client-wait-test.sh soak.sh; do
        printf '[perms=644] rt-moms/board/%s=%s/v3/RT-MOMS/board/%s\n' "$name" "$image" "$name"
    done
    printf '[perms=644] rt-moms/recording/bin/Chen2020_c1_T25_discharge.bin=%s/recording/Chen2020_c1_T25_discharge.bin\n' "$image"
    printf '[perms=644] rt-moms/recording/bin/channels/r1_voltage.bin=%s/recording/r1_voltage.bin\n' "$image"
} > "$image/local/snippets/system_files.custom"
printf '%s\n' '/system/bin/rt-moms-run &' > "$image/local/snippets/post_start.custom"
cd "$image"
mkqnximage --type=qemu --arch=x86_64 --cpu=1 --ram=1G --hostname=rt-moms-dry-run --noprompt --force --build
