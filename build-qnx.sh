#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

: "${QNX_HOST:?Source the QNX SDP 8.0 environment before building.}"
target="${1:-$PWD/build/target}"
mkdir -p "$target/bin" "$target/workloads"
flags=(-Vgcc_ntox86_64 -D_QNX_SOURCE -std=c11 -Wall -Wextra -Werror -O2)

qcc "${flags[@]}" src/rollout.c src/process.c -o "$target/bin/rollout-proof"
qcc "${flags[@]}" src/trial.c src/parcel.c src/process.c -o "$target/bin/rollout-parcel"
qcc "${flags[@]}" src/trial.c src/spooler.c src/process.c -o "$target/bin/rollout-spooler"
for version in 1 2; do
    qcc "${flags[@]}" -DROUTER_VERSION="$version" src/parcel_router.c src/process.c -o "$target/bin/parcel-router-v$version"
    qcc "${flags[@]}" -DWRITER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-writer-v$version"
    qcc "${flags[@]}" -DREADER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-reader-v$version"
    qcc "${flags[@]}" -DINDEXER_VERSION="$version" src/spool_worker.c -o "$target/bin/spool-indexer-v$version"
done
cp workloads/*.conf "$target/workloads/"
