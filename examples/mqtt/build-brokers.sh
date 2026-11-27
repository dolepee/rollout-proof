#!/usr/bin/env bash
set -euo pipefail

: "${QNX_HOST:?Source the QNX SDP 8.0 environment first.}"
archives="$(cd "${1:?Usage: build-brokers.sh ARCHIVE_DIRECTORY OUTPUT_DIRECTORY}" && pwd)"
destination="${2:?Usage: build-brokers.sh ARCHIVE_DIRECTORY OUTPUT_DIRECTORY}"
mkdir -p "$destination"
destination="$(cd "$destination" && pwd)"
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT

(
    cd "$archives"
    sha256sum --check <<'HASHES'
fcdb47e340864c545146681af7253399cc292e41775afd76400fda5b0d23d668  mosquitto-1.5.5.tar.gz
d5bdc13cc668350026376d57fc14de10aaee029f6840707677637d15e0751a40  mosquitto-1.5.6.tar.gz
HASHES
)

build_broker() {
    local release="$1" generation="$2"
    tar -xzf "$archives/mosquitto-$release.tar.gz" -C "$scratch"
    # QNX 8 supplies the dynamic-loader API in libc. The older Makefile adds a separate libdl.
    make -C "$scratch/mosquitto-$release/src" -j "${ROLLOUT_MQTT_BUILD_JOBS:-2}" mosquitto \
        UNAME=QNX CC='qcc -Vgcc_ntox86_64' CFLAGS='-O2' CPPFLAGS='-D_QNX_SOURCE' \
        BROKER_LIBS='-lm -lsocket' \
        WITH_TLS=no WITH_TLS_PSK=no WITH_UUID=no WITH_WEBSOCKETS=no WITH_SYSTEMD=no
    cp "$scratch/mosquitto-$release/src/mosquitto" "$destination/mosquitto-v$generation"
}

build_broker 1.5.5 1
build_broker 1.5.6 2
sha256sum "$destination"/mosquitto-v{1,2}
