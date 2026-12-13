#!/usr/bin/env bash
# Build only into a new private area on a licensed QNX SDP 8 Linux host.
# No installation, account handling, network requests or device connection.
set -eu
umask 077
: "${QNX_TARGET:?Source qnxsdp-env.sh first}"
: "${QNX_HOST:?Source qnxsdp-env.sh first}"
if test "$#" -ne 2; then
    echo "Usage: bash build-current.sh ARCHIVE_DIR NEW_OUTPUT" >&2
    exit 1
fi
examples=$(cd "$(dirname "$0")/../publisher" && pwd)
archives=$(cd "$1" && pwd)
mkdir "$2"
cd "$2"
case "$PWD" in *[!A-Za-z0-9_./-]*) echo 'Use a simple output path without spaces.' >&2; exit 1;; esac
mkdir cjson tmp
export TMPDIR=$PWD/tmp
for v in 2.0.23 2.1.4; do
    cp "$archives/mosquitto-$v.tar.gz" .
done
cp "$archives/cJSON.c" "$archives/cJSON.h" cjson/
sha256sum --check <<'PIN'
dc815cbd9f27db2fa7fcb06390f7ec1d65b5300827f4c1c7402e62ce9cfd5660  mosquitto-2.0.23.tar.gz
ca30b26ccd3041c0e11fc407fe4f2e62bc445e8d8dea94a083cc60c09bd5ea30  mosquitto-2.1.4.tar.gz
298581a04a36c0165da4b0aade235c23088cb2faa58651d720ea2f3706ed0b0d  cjson/cJSON.c
25b0145150d500498e4d209cec69c18c42cf818bffcc54690be3b895a2a16dee  cjson/cJSON.h
PIN
for v in 2.0.23 2.1.4; do
    tar -xzf "mosquitto-$v.tar.gz"
    grep -Fx "VERSION=$v" "mosquitto-$v/config.mk"
done
qcc -Vgcc_ntox86_64 -D_QNX_SOURCE -O1 -c cjson/cJSON.c -o cjson/cJSON.o
ntox86_64-ar rcs cjson/libcjson.a cjson/cJSON.o
# Broker-only features for loopback tests. Use the SDP's TLS libraries and
# kernel socket API; QNX provides the dynamic loader through libc, not libdl.
flags=(UNAME=QNX CC='qcc -Vgcc_ntox86_64' CFLAGS=-O1 WITH_TLS=yes WITH_TLS_PSK=no
       WITH_BRIDGE=no WITH_UNIX_SOCKETS=no WITH_EPOLL=no WITH_WEBSOCKETS=no
       WITH_MEMORY_TRACKING=no WITH_SYSTEMD=no)
make -C mosquitto-2.0.23/src mosquitto -j3 "${flags[@]}" CPPFLAGS=-D_QNX_SOURCE \
    WITH_CJSON=no BROKER_LDADD='-lsocket -lm -lssl -lcrypto'
flags+=(AR=ntox86_64-ar CPPFLAGS="-D_QNX_SOURCE -I$PWD -I$PWD/cjson"
        WITH_HTTP_API=no WITH_SQLITE=no WITH_ARGON2=no WITH_THREADING=no)
make -C mosquitto-2.1.4/libcommon libmosquitto_common.a -j3 "${flags[@]}"
make -C mosquitto-2.1.4/src mosquitto -j3 "${flags[@]}" \
    LOCAL_LDADD="-Wl,--whole-archive ../libcommon/libmosquitto_common.a -Wl,--no-whole-archive -L$PWD/cjson -lcjson -lsocket -lm -lssl -lcrypto"
sha256sum mosquitto-2.0.23/src/mosquitto mosquitto-2.1.4/src/mosquitto
root=$PWD
for p in "$root/mosquitto-2.0.23/src/mosquitto" "$root/mosquitto-2.1.4/src/mosquitto" "$QNX_TARGET/x86_64/usr/bin/openssl"; do test -x "$p"; done
# Refuse to reuse a populated image folder.
mkdir mqtt-lab
cd mqtt-lab
mkdir -p local/snippets
cat > ready.sh <<'LAB'
#!/bin/sh
sleep 3
printf '\nROLLOUT_LAB_READY=1\n'
LAB
{
    printf '[perms=755] bin/rollout-ready=%s/ready.sh\n' "$PWD"
    printf '[perms=755] rollout-proof/bin/verify-sha=%s/x86_64/usr/bin/openssl\n' "$QNX_TARGET"
    printf '[perms=755] rollout-proof/bin/mosquitto-v1=%s/mosquitto-2.0.23/src/mosquitto\n' "$root"
    printf '[perms=755] rollout-proof/bin/mosquitto-v2=%s/mosquitto-2.1.4/src/mosquitto\n' "$root"
} > local/snippets/system_files.custom
printf '%s\n' '/system/bin/rollout-ready &' > local/snippets/post_start.custom
mkqnximage --type=qemu --arch=x86_64 --cpu=1 --ram=1G --hostname=rollout-lab --noprompt --force --build
for p in ifs.bin disk-qemu disk-qemu.vmdk; do test -s "output/$p"; done
sha256sum output/ifs.bin output/disk-qemu output/disk-qemu.vmdk

cd "$root"
python3 - "$examples" <<'PROFILES'
import hashlib, json, sys
from pathlib import Path

def sha(filename):
    h = hashlib.sha256()
    with Path(filename).open('rb') as fp:
        for block in iter(lambda: fp.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

example = Path(sys.argv[1])
app = json.loads((example/"receipt.publisher.json").read_bytes())
assert app["source"]["version"] == "2.1.4"
app["source"]["broker_sha256"] = sha("mosquitto-2.1.4/src/mosquitto")
target = dict(version="2.0.23", ready="ROLLOUT_LAB_READY=1",
              broker_sha256=sha("mosquitto-2.0.23/src/mosquitto"),
              ifs_sha256=sha("mqtt-lab/output/ifs.bin"),
              disk_sha256=sha("mqtt-lab/output/disk-qemu"))
for name, contents in (("receipt.publisher.json", app), ("receipt.target.json", target)):
    Path(name).write_text(json.dumps(contents, indent=2)+"\n", encoding="utf-8")
print("BUILD ONLY. Review receipt.publisher.json and receipt.target.json against these hashes.")
PROFILES
