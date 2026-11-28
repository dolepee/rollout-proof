#!/bin/sh
set -eu
. /system/rt-moms/common.sh
trap stop_server 0
[ "$#" -ge 3 ]
[ "$1" = upgrade ]
shift
scratch=$(mktemp -d /data/rt-moms-trial.XXXXXXXX)
server=2
client=2
admission=open
pending=$scratch/pending
old_completed=0
step=0

metric()
{
    printf '%s %s %s\n' "$step" "$1" "$2"
}

measure()
{
    out=$scratch/$step
    rc=0
    run_request "$client" "$out" voltage || rc=$?
    log_request "$out" "$scratch-step$step-s$server-c$client" "$rc" >&2
    if [ "$rc" -eq 0 ]; then
        check_request "$out" || return 1
        compare_outputs "$out" "$RTMOMS_CONTROLS/v$client/voltage" || return 1
        metric complete 1
        metric result_match 1
    elif [ "$server" != "$client" ] && grep -q 'incompatible shared-memory header' "$out/client.log"; then
        [ ! -f "$out/raw.bin" ] && [ ! -f "$out/sorted.bin" ] &&
            [ ! -f "$out/filtered.bin" ] && [ ! -f "$out/medians.csv" ] || return 1
        metric complete 0
        metric result_match 0
    else
        cat "$out/client.log" >&2
        return 1
    fi
}

enqueue_or_run()
{
    if [ "$admission" = paused ]; then
        [ ! -e "$pending" ]
        printf '%s\n' "$1" > "$pending"
        return
    fi
    measure
}

start_server "$server" "$scratch/server-v$server.log"
measure
metric request_preserved 1
for component do
    step=$((step + 1))
    case "$component" in
        server)
            server=3
            start_server "$server" "$scratch/server-v$server.log"
            measure
            ;;
        client)
            client=3
            measure
            ;;
        drain)
            run_request "$client" "$scratch/old-admitted" voltage &
            inflight=$!
            admission=paused
            kill -0 "$inflight"
            admission_closed=$("$base/bin/probe" time)
            enqueue_or_run voltage-queued
            wait "$inflight"
            check_request "$scratch/old-admitted"
            compare_outputs "$scratch/old-admitted" "$RTMOMS_CONTROLS/v2/voltage"
            log_request "$scratch/old-admitted" "$scratch-drained-v2" 0 >&2
            old_completed=1
            [ "$(cat "$pending")" = voltage-queued ]
            printf 'RTMOMS_DRAIN trial=%s old_completed=%s pending=voltage-queued\n' "$scratch" "$old_completed" >&2
            metric request_preserved 1
            ;;
        cutover)
            [ "$admission" = paused ] && [ "$old_completed" -eq 1 ]
            [ "$(cat "$pending")" = voltage-queued ]
            server=3
            client=3
            start_server "$server" "$scratch/server-v$server.log"
            [ "$(cat "$pending")" = voltage-queued ]
            printf 'RTMOMS_CUTOVER trial=%s admission=paused pending=voltage-queued\n' "$scratch" >&2
            metric request_preserved 1
            ;;
        resume)
            [ "$(cat "$pending")" = voltage-queued ]
            admission=open
            enqueue_or_run voltage-queued
            [ "$server" = "$client" ]
            rm "$pending"
            duration=$(( $("$base/bin/probe" time) - admission_closed ))
            printf 'RTMOMS_RESUME trial=%s completed=voltage-queued pending=0 elapsed_guest_ms=%s\n' "$scratch" "$duration" >&2
            metric request_preserved 1
            ;;
        *) exit 1 ;;
    esac
done
