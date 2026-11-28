#!/bin/sh
set -eu
. /system/rt-moms/common.sh
status=1
trap 'stop_server; printf "RTMOMS_QNX_STATUS=%s\n" "$status"' 0
checker=$base/bin/rollout-proof
export RTMOMS_CONTROLS=/data/rt-moms-controls
mkdir -p "$RTMOMS_CONTROLS"

printf 'RTMOMS_TARGET=%s\n' "$(uname -srm)"
cat "$base/revisions.txt"
for target in "$checker" "$payload" "$data/bin/channels/r1_voltage.bin" \
    "$base/bin/v2/sortmed-server" "$base/bin/v2/sortmed-client" \
    "$base/bin/v3/sortmed-server" "$base/bin/v3/sortmed-client" \
    /system/bin/rt-moms-run "$base/adapter" "$base/common.sh" "$base/online.conf" "$base/coordinated.conf"; do
    digest=$("$base/bin/verify-sha" dgst -sha256 "$target")
    printf 'RTMOMS_SHA256 %s %s\n' "$target" "${digest##* }"
done

for version in 2 3; do
    printf 'RTMOMS_BASELINE protocol=v%s\n' "$version"
    mkdir -p "$RTMOMS_CONTROLS/v$version"
    for test in test_shared_memory test_protocol test_median test_mergesort test_sensor test_block_loader test_kpi; do
        rc=0
        (cd "$RTMOMS_CONTROLS/v$version" && "$base/bin/v$version/$test" "$data") \
            > "$RTMOMS_CONTROLS/v$version/$test.log" 2>&1 || rc=$?
        printf 'RTMOMS_MODULE protocol=v%s %s exit=%s\n' "$version" "$test" "$rc"
        if [ "$rc" -ne 0 ]; then
            cat "$RTMOMS_CONTROLS/v$version/$test.log" >&2
            exit 1
        fi
        tail -5 "$RTMOMS_CONTROLS/v$version/$test.log"
    done
    start_server "$version" "$RTMOMS_CONTROLS/v$version/server.log"
    for channel in voltage current temperature time; do
        out=$RTMOMS_CONTROLS/v$version/$channel
        rc=0
        run_request "$version" "$out" "$channel" || rc=$?
        log_request "$out" "control-v$version-$channel" "$rc"
        if [ "$rc" -ne 0 ] || ! check_request "$out"; then
            cat "$out/client.log" >&2
            exit 1
        fi
    done
    stop_server
done

if compare_outputs "$RTMOMS_CONTROLS/v2/voltage" "$RTMOMS_CONTROLS/v3/voltage"; then
    printf 'RTMOMS_BASELINE_VOLTAGE_FILES_MATCH=1\n'
else
    printf 'RTMOMS_BASELINE_VOLTAGE_FILES_MATCH=0\n'
fi

scripts=$base/board
PATH="$base/bin/v3:$PATH" WORK=/data/rt-moms-upstream-wait sh "$scripts/client-wait-test.sh" "$payload"
printf 'RTMOMS_STARTUP_WAIT_V3=0\n'
PATH="$base/bin/v3:$PATH" WORK=/data/rt-moms-upstream-soak PAYLOAD="$payload" sh "$scripts/soak.sh" 20
printf 'RTMOMS_SOAK_V3=0\n'

gate()
{
    label=$1
    expected=$2
    shift 2
    observed=0
    "$checker" gate "$@" || observed=$?
    printf 'RTMOMS_GATE %s exit=%s\n' "$label" "$observed"
    [ "$observed" -eq "$expected" ]
}

gate online-search 2 "$base/online.conf" upgrade
gate coordinated 0 "$base/coordinated.conf" upgrade drain cutover resume
status=0
