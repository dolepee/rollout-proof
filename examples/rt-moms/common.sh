base=/system/rt-moms
data=$base/recording
payload=$data/bin/Chen2020_c1_T25_discharge.bin
server_pid=

stop_server()
{
    if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
        server_pid=
    fi
}

start_server()
{
    stop_server
    "$base/bin/v$1/sortmed-server" > "$2" 2>&1 &
    server_pid=$!
    "$base/bin/probe"
}

run_request()
(
    set -eu
    revision=$1
    out=$2
    channel=$3
    mkdir -p "$out"
    cd "$out"
    exec "$base/bin/v$revision/sortmed-client" "$payload" interleaved "$channel" 100 > client.log 2>&1
)

check_request()
{
    log=$1/client.log
    grep -q '^recording complete: samples=60000 ' "$log" &&
        grep -q '^output written:' "$log" &&
        awk '/^pulse: job=/ {
                n++; if ($2 != "job=" n) mismatch=1
            }
            /^job=[0-9]+ samples=/ {
                j++; if ($1 != "job=" j) mismatch=1
            }
            END { exit !(n == 4 && j == 4 && !mismatch) }' "$log"
}

compare_outputs()
{
    for file in raw.bin sorted.bin filtered.bin medians.csv; do
        cmp -s "$1/$file" "$2/$file" || return 1
    done
}

log_request()
{
    out=$1
    label=$2
    result=$3
    printf 'RTMOMS_REQUEST %s exit=%s\n' "$label" "$result"
    awk -v label="$label" '/^pulse:|^job=|^recording complete:|^cross-check:|^output written:|incompatible shared-memory header/ {
        print "RTMOMS_CLIENT " label " " $0
    }' "$out/client.log"
    if [ "$result" -eq 0 ]; then
        for file in raw.bin sorted.bin filtered.bin medians.csv; do
            digest=$("$base/bin/verify-sha" dgst -sha256 "$out/$file")
            printf 'RTMOMS_OUTPUT %s %s sha256=%s\n' "$label" "$file" "${digest##* }"
        done
    fi
}
