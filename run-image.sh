#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
usage() {
    printf 'Usage: run-image.sh IMAGE_DIRECTORY [--require-mqtt | --mqtt-recovery SUITE_CAPTURE | --rt-moms SUITE_CAPTURE]\n' >&2
    exit 1
}
mode=${2:-}
terminal=ROLLOUT_QEMU_STATUS
marker=ROLLOUT_
qemu_options=(-display none -monitor none -nic none)
case "$#:$mode" in
    1:) verify_flags=(--require-reviewed --require-provenance) ;;
    2:--require-mqtt) verify_flags=(--require-mqtt --require-provenance) ;;
    3:--mqtt-recovery)
        suite_capture="$(cd "$(dirname "$3")" && pwd)/$(basename "$3")"
        verify_flags=(--require-mqtt --require-provenance)
        terminal=MQTT_RECOVERY_QNX_STATUS
        marker=MQTT_RECOVERY_
        ;;
    3:--rt-moms)
        suite_capture="$(cd "$(dirname "$3")" && pwd)/$(basename "$3")"
        verify_flags=(--require-provenance)
        terminal=RTMOMS_QNX_STATUS
        ;;
    *) usage ;;
esac
if ! cd -- "$1" 2>/dev/null || [[ ! -f ifs.bin || ! -f disk-qemu || ! -f disk-qemu.vmdk ]]; then
    printf '%s\n' 'No usable QNX image here. Build it first with bash build-image.sh using an entitled QNX SDP, or pass a directory containing all three files: ifs.bin, disk-qemu, and disk-qemu.vmdk. See README: Build and run the earlier native suite in QEMU.' >&2
    exit 1
fi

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
"$qemu" "${qemu_options[@]}" -serial "file:$raw" -m 1G -smp 1 -cpu max \
    -icount shift=0,sleep=off -no-reboot -snapshot \
    -drive file=disk-qemu.vmdk,format=vmdk,if=ide -kernel ifs.bin > "$scratch/qemu.log" 2>&1 &
emulator=$!
for ((attempt = 0; attempt < timeout_seconds; ++attempt)); do
    if grep -q "${terminal}=[0-9]" "$raw" || ! kill -0 "$emulator" 2>/dev/null; then
        break
    fi
    sleep 1
done
stop_emulator

perl -pe 's/\e\[[0-?]*[ -\/]*[@-~]//g; s/\r//g' "$raw" > "$scratch/serial-clean.log"
if [[ "$mode" == "--rt-moms" ]]; then
    tr -d '\000-\010\013\014\016-\037' < "$scratch/serial-clean.log" > "$scratch/evidence.log"
else
    grep -E "^\{\"event\":|^$marker" "$scratch/serial-clean.log" > "$scratch/evidence.log" || true
fi
if ! grep -qx "${terminal}=0" "$scratch/evidence.log"; then
    tail -45 "$scratch/serial-clean.log" >&2
    tail -15 "$scratch/qemu.log" >&2
    exit 1
fi
report_input="$scratch/evidence.log"
if [[ "$mode" == "--rt-moms" ]]; then
    report_input="$suite_capture"
    verify_flags+=(--rt-moms "$scratch/evidence.log")
elif [[ "$mode" == "--mqtt-recovery" ]]; then
    report_input="$suite_capture"
    verify_flags+=(--mqtt-recovery "$scratch/evidence.log" --mqtt-recovery-adapter "$PWD/evidence.adapter.sha256")
fi
PYTHONDONTWRITEBYTECODE=1 python3 "$script_dir/verify-report.py" "$report_input" "${verify_flags[@]}" >/dev/null
mv "$scratch/serial.log" "$scratch/serial-clean.log" "$scratch/qemu.log" .
mv "$scratch/evidence.log" evidence.log
grep -E '"event":"(decision|search_coverage)"|^ROLLOUT_.*_(END|STATUS)=|^MQTT_RECOVERY_(RETAINED|V1_ERROR|QNX_STATUS)|^RTMOMS_(DRAIN|CUTOVER|RESUME|GATE|QNX_STATUS)' evidence.log
