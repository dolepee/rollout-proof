#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

: "${QNX_HOST:?Source the QNX SDP 8.0 environment before building.}"
: "${QNX_TARGET:?Source the QNX SDP 8.0 environment before building.}"
target="${1:-$PWD/build/target}"
mkdir -p "$target/bin" "$target/workloads"
flags=(-Vgcc_ntox86_64 -D_QNX_SOURCE -std=c11 -Wall -Wextra -Werror -O2)
sqlite="$QNX_TARGET/x86_64/usr/lib/libsqlite3-noicuS.a"
if [[ ! -r "$sqlite" ]]; then
    printf 'Install the QNX SDP 8.0 SQLite Database package before building.\n' >&2
    exit 1
fi

qcc "${flags[@]}" src/rollout.c src/process.c -o "$target/bin/rollout-proof"
qcc "${flags[@]}" src/trial.c src/parcel.c src/process.c -o "$target/bin/rollout-parcel"
qcc "${flags[@]}" src/trial.c src/spooler.c src/process.c -o "$target/bin/rollout-spooler"
qcc "${flags[@]}" -DEXPANDED_PIPELINE src/trial.c src/spooler.c src/spool_pipeline.c src/process.c \
    -o "$target/bin/rollout-pipeline"
qcc "${flags[@]}" src/trial.c src/watchdog.c src/process.c -o "$target/bin/rollout-watchdog"
if [[ -n "${ROLLOUT_MQTT_BROKERS:-}" ]]; then
    for version in 1 2; do
        test -x "$ROLLOUT_MQTT_BROKERS/mosquitto-v$version"
        cp "$ROLLOUT_MQTT_BROKERS/mosquitto-v$version" "$target/bin/"
    done
    qcc "${flags[@]}" src/trial.c src/mqtt.c src/process.c -lsocket -o "$target/bin/rollout-mqtt"
fi
for broken in 0 1; do
    suffix=
    if [[ "$broken" == 1 ]]; then suffix=-broken; fi
    qcc "${flags[@]}" -DLIVE_BROKEN="$broken" src/trial.c src/live.c src/process.c \
        "$sqlite" -lz -lm -o "$target/bin/rollout-live$suffix"
done
for version in 1 2; do
    qcc "${flags[@]}" -DROUTER_VERSION="$version" src/parcel_router.c src/process.c -o "$target/bin/parcel-router-v$version"
    qcc "${flags[@]}" -DWRITER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-writer-v$version"
    qcc "${flags[@]}" -DREADER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-reader-v$version"
    qcc "${flags[@]}" -DINDEXER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-indexer-v$version"
    qcc "${flags[@]}" -DSTAGE_VERSION="$version" src/spool_stage.c -o "$target/bin/spool-stage-v$version"
    qcc "${flags[@]}" -DHEARTBEAT_WORKER -DHEARTBEAT_VERSION="$version" src/heartbeat.c src/process.c \
        -o "$target/bin/heartbeat-worker-v$version"
    qcc "${flags[@]}" -DHEARTBEAT_VERSION="$version" src/heartbeat.c src/process.c \
        -o "$target/bin/heartbeat-watchdog-v$version"
    qcc "${flags[@]}" -DWRITER_VERSION="$version" src/live_writer.c src/process.c \
        "$sqlite" -lz -lm -o "$target/bin/live-writer-v$version"
    qcc "${flags[@]}" -DREADER_VERSION="$version" src/live_reader.c \
        "$sqlite" -lz -lm -o "$target/bin/live-reader-v$version"
done
cp workloads/*.conf "$target/workloads/"
{
    sed 's/^name pipeline$/name pipeline-unsafe/' workloads/pipeline.conf
    printf '\n# Negative control: the old restore worker rejects archives written by v2.\n'
    printf 'commute upgrade restore archive\n'
} > "$target/workloads/pipeline-unsafe.conf"
