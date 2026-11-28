#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
if (( $# < 1 || $# > 2 )) || [[ $# == 2 && "$2" != --require-mqtt ]]; then
    printf 'Usage: run-image.sh IMAGE_DIRECTORY [--require-mqtt]\n' >&2
    exit 1
fi
verify_flags=(--require-reviewed --require-provenance)
if (( $# == 2 )); then
    verify_flags+=(--require-mqtt)
fi
cd "$1"

qemu="${ROLLOUT_QEMU:-qemu-system-x86_64}"
timeout_seconds="${ROLLOUT_QEMU_TIMEOUT_SECONDS:-360}"
if [[ ! "$timeout_seconds" =~ ^[1-9][0-9]{0,5}$ ]]; then
    printf 'ROLLOUT_QEMU_TIMEOUT_SECONDS must be a positive number of seconds.\n' >&2
    exit 1
fi
scratch="$PWD/.rollout-run"
if ! mkdir "$scratch"; then
    printf 'Cannot reserve the rehearsal directory %s\n' "$scratch" >&2
    exit 1
fi

emulator=
stop_emulator() {
    if [[ -n "$emulator" ]]; then
        kill "$emulator" 2>/dev/null || true
        wait "$emulator" 2>/dev/null || true
        emulator=
    fi
}
cleanup() {
    local status=$? failed
    stop_emulator
    if (( status != 0 )); then
        if failed=$(mktemp -d "$PWD/failed-run.XXXXXXXX") && mv "$scratch" "$failed/logs"; then
            printf 'Rehearsal failed. Logs saved to %s/logs\n' "$failed" >&2
        else
            printf 'Rehearsal failed. Logs remain in %s\n' "$scratch" >&2
        fi
        return "$status"
    fi
    rm -f "$scratch/serial.log" "$scratch/serial-clean.log" "$scratch/qemu.log" "$scratch/evidence.log"
    rmdir "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

raw="$scratch/serial.log"
: > "$raw"
"$qemu" -display none -monitor none -serial "file:$raw" -m 1G -smp 1 -cpu max \
    -icount shift=0,sleep=off -no-reboot -snapshot \
    -drive file=disk-qemu.vmdk,format=vmdk,if=ide -kernel ifs.bin > "$scratch/qemu.log" 2>&1 &
emulator=$!
for ((attempt = 0; attempt < timeout_seconds; ++attempt)); do
    if grep -q 'ROLLOUT_QEMU_STATUS=[01]' "$raw" || ! kill -0 "$emulator" 2>/dev/null; then
        break
    fi
    sleep 1
done
stop_emulator

perl -pe 's/\e\[[0-?]*[ -\/]*[@-~]//g; s/\r//g' "$raw" > "$scratch/serial-clean.log"
grep -E '^\{"event":|^ROLLOUT_' "$scratch/serial-clean.log" > "$scratch/evidence.log" || true
if ! grep -qx 'ROLLOUT_QEMU_STATUS=0' "$scratch/evidence.log"; then
    tail -45 "$scratch/serial-clean.log" >&2
    tail -15 "$scratch/qemu.log" >&2
    exit 1
fi
PYTHONDONTWRITEBYTECODE=1 python3 "$script_dir/verify-report.py" "$scratch/evidence.log" "${verify_flags[@]}" >/dev/null
mv "$scratch/serial.log" "$scratch/serial-clean.log" "$scratch/qemu.log" .
mv "$scratch/evidence.log" evidence.log
grep -E '"event":"(decision|search_coverage)"|^ROLLOUT_.*_(END|STATUS)=' evidence.log
