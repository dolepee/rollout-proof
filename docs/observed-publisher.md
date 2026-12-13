# Test an existing MQTT publisher on QNX 8

A ticket printer was moved from head A to B, then to C. During the same change window a publisher added a translation and retired a banner. After rollback the broker can answer every health check and still serve that banner. Which recovery plan delivers what the application actually requires?

Use only a private development machine, synthetic data and a disposable image. This is a single writer rehearsal, not a production collector.

## Verify the recorded decision first

Use Python 3.10 or later from the checkout. Run each command separately; the first command is supposed to return a nonzero status. No packages, network, SDK or guest are needed.

```sh
python3 rollback.py example receipt --plan backup-positive
python3 rollback.py example receipt
python3 tests/test-client.py
```

These commands check a [captured client session](../evidence/publisher/receipt/source/journal.jsonl) against the [source guest](../evidence/publisher/receipt/source/serial.jsonl), reconstruct its [closed export](../evidence/publisher/receipt/journal.jsonl), then check a [separate destination guest](../evidence/import/receipt/serial.jsonl). The same recording yields both decisions.

| Recovery tested on Mosquitto 2.0.23 | After restart | Operator action |
| --- | --- | --- |
| Restore logical baseline | 1/4 | Hold. Wrong device, translation missing, banner returned. |
| Replay changes on an empty broker | 3/4 | Hold. The unchanged language was lost. |
| Replay positive writes over baseline | 3/4 | Hold. The retired banner returned. |
| Replay all acknowledged changes over baseline | 4/4 | Qualified in this rehearsal only. |

The source used Mosquitto 2.1.4. These are [upstream November 17, 2026 releases](https://mosquitto.org/blog/2026/11/version-2-1-3-released/) built for QNX 8.0.0 x86pc. The operator requires a return to 2.0.23. This does **not** show that the two versions have incompatible database formats. It tests a logical restore policy, not an in-place downgrade. The [older format experiment](mandatory-rollback.md) is separate.

## 1. Build a disposable target

Skip this section if the owner of the lab already supplied you with the three guest files, its two generated profiles and a trusted build record. Never substitute hashes from a failing image.

Build on x86_64 Linux with a licensed [QNX SDP 8.0 installation](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.quickstart/topic/install_host.html) and its x86_64 development tools, standard QEMU image components and OpenSSL 3 libraries. The recipe uses Bash, GNU make, sha256sum, tar, Python 3, qcc, ntox86_64-ar and mkqnximage. No CMake, SQLite package or system installation of cJSON is needed by this recipe. On an offline build machine, transfer the four public inputs from a connected host instead. The script checks their exact digests before compiling.

```sh
mkdir -p build/archives
for v in 2.0.23 2.1.4; do
  curl --fail --location --proto '=https' "https://mosquitto.org/files/source/mosquitto-$v.tar.gz" \
    --output "build/archives/mosquitto-$v.tar.gz"
done
for file in cJSON.c cJSON.h; do
  curl --fail --location --proto '=https' "https://raw.githubusercontent.com/DaveGamble/cJSON/v1.7.19/$file" \
    --output "build/archives/$file"
done
. "$HOME/qnx800/qnxsdp-env.sh"
bash examples/mqtt/build-current.sh build/archives build/current
```

Adjust the SDK path if needed. Run in a simple directory without spaces and use a new output path. The [build recipe](../examples/mqtt/build-current.sh) uses the two unchanged upstream archives and [cJSON 1.7.19](https://github.com/DaveGamble/cJSON/releases/tag/v1.7.19). It follows the QNX compiler and socket conventions in [QNX Ports](https://github.com/qnx-ports/build-files/tree/main/ports/mosquitto), not the older default fork. It builds only lab brokers with persistence and the SDK's TLS libraries, not a full production distribution. The listener itself uses plain guest loopback. There is no package installation or device deployment.

Record the build hashes separately. The script creates **receipt.publisher.json** and **receipt.target.json** in `build/current`. Review the version and hash fields against that record. Rebuilds can have different image hashes. The profiles checked into `examples/publisher/` identify the original recording, not every rebuild.

On the QEMU host use Python 3.10+, a POSIX shell and `qemu-system-x86_64` (tested on macOS with QEMU 11.1.3). Within your licensing terms, keep the generated profiles under `build/current/` and the three files `ifs.bin`, `disk-qemu` and `disk-qemu.vmdk` together under `build/current/mqtt-lab/output/`. Never publish a guest image or include credentials or private data in it. The guest needs the standard developer serial console, GNU awk with TCP support, base64, sleep and timeout. Its startup script prints a readiness marker and starts **no** broker.

```sh
umask 077
mkdir build/source-guest build/destination-guest
for file in ifs.bin disk-qemu disk-qemu.vmdk; do
  cp "build/current/mqtt-lab/output/$file" build/source-guest/
  cp "build/current/mqtt-lab/output/$file" build/destination-guest/
done
```

## 2. Approve inputs before observing

Keep the following shell open in the source root. The [sample publisher profile](../examples/publisher/receipt.publisher.json) contains only a seed, identity label, base revision and intended source version and hash. **It contains no change list.** Your [operator requirements](../examples/publisher/receipt.requirements.json) specify the exact destination, independently known final revision and required settings. For a different application edit copies of the generated publisher profile and requirements, not the checker. Keep the trusted binary and guest pins.

```sh
APP=build/current/receipt.publisher.json
TARGET=build/current/receipt.target.json
GOAL=examples/publisher/receipt.requirements.json
for guest in build/source-guest build/destination-guest; do
  python3 rollback.py preflight --publisher "$APP" --requirements "$GOAL" \
    --target "$TARGET" --guest "$guest"
done
```

Both checks must pass with the same **Input SHA256**. Check its inputs. Set `INPUT` to the approved value in this shell. Preflight checks host and image pins, not guest runtime behavior.

## 3. Observe one publisher, in two terminals

Before starting, prepare the Paho client in terminal B as described below. Then run in terminal A:

```sh
: "${INPUT:?Set INPUT to the approved preflight digest}"
SRC=build/receipt-export
python3 rollback.py observe --publisher "$APP" --requirements "$GOAL" \
  --target "$TARGET" --guest build/source-guest --pin "$INPUT" --out "$SRC"
```

In terminal B, from the same checkout, use an existing Eclipse Paho 2.1.0 Python installation or prepare the exact pure Python wheel below **before** starting terminal A. The latter does not install packages or require pip. Use only the published [Eclipse Paho wheel](https://pypi.org/project/paho-mqtt/2.1.0/).

```sh
mkdir -p build
curl --fail --location --proto '=https' \
  'https://files.pythonhosted.org/packages/c4/cb/00451c3cf31790287768bb12c6bec834f5d292eaf3022afc88e14b8afc94/paho_mqtt-2.1.0-py3-none-any.whl' \
  --output build/paho.whl
python3 -c 'from hashlib import sha256; from pathlib import Path; raise SystemExit(sha256(Path("build/paho.whl").read_bytes()).hexdigest() != "6db9ba9b34ed5bc6b6e3812718c7e06e2fd7444540df2455d2c51bd58808feee")'
```

Stop if the checksum command fails. When terminal A prints **READY**, the local socket is available for 120 seconds. With the checked wheel, run this in terminal B:

```sh
PYTHONPATH="$PWD/build/paho.whl" python3 -BS examples/publisher/receipt-app.py build/receipt-export/publisher.sock
```

With Paho already installed, use `python3 examples/publisher/receipt-app.py build/receipt-export/publisher.sock` instead. This [application](../examples/publisher/receipt-app.py) imports only Paho and the standard library. It should print four PUBACKs. To use your existing application instead, select [Paho's Unix socket transport](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html) and connect it to the printed path. Follow the constraints below. The application need not write a journal or know how the release decision is made.

Terminal A must finish successfully too. A caller receiving an acknowledgement alone does not prove persistence. The host restarts the source broker and checks subscribers before issuing an export. Keep the **Source receipt SHA256** as `SOURCE_RECEIPT` and the **Contract SHA256** as `CONTRACT`, independently of the files. Review the frozen contract before using it. A failed attempt needs a new output directory.

## 4. Rehearse, then check the exact destination receipt

In terminal A, after setting the two variables above:

```sh
python3 rollback.py verify-source --record "$SRC" --receipt "$SOURCE_RECEIPT"
python3 rollback.py rehearse --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --baseline "$SRC/baseline.json" --journal "$SRC/journal.jsonl" \
  --guest build/destination-guest --out build/receipt-trial
```

The four plans use only the destination broker, each with a fresh process restart before verification. Save the new **Receipt SHA256** separately as `DEST_RECEIPT`. Do not replace it with a digest calculated from the evidence under review. Check both commands separately:

```sh
python3 rollback.py verify --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --record build/receipt-trial --receipt "$DEST_RECEIPT"
python3 rollback.py verify --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --record build/receipt-trial --receipt "$DEST_RECEIPT" --plan backup-positive
```

For the sample the first qualifies the complete plan (exit 0). The second says **HOLD** for the explicitly requested plan (exit 2), even when another plan qualified. An incomplete journal must **STOP** before boot (exit 3). For the four-write sample only:

```sh
head -n 3 "$SRC/journal.jsonl" >build/partial.jsonl
python3 rollback.py rehearse --contract "$SRC/contract.json" --pin "$CONTRACT" \
  --baseline "$SRC/baseline.json" --journal build/partial.jsonl \
  --guest build/destination-guest --out build/rejected
```

## Exactly what was tested

* A single local publisher, one fresh MQTT 3.1.1 clean session, one alphanumeric client ID (1 to 23 characters), keepalive 60, no credentials or will. Use 1 to 16 consecutive QoS 1 retained writes, IDs 1 through N, one in flight at a time. Empty retained payload means delete. Send a clean DISCONNECT and close the socket. The reader allows 20 seconds between reads. No retry, reconnect, subscription, ping, wildcards, multiple writers, TLS ingress or arbitrary protocol support.
* The operator lists 1 to 8 exact topics of 1 to 96 ASCII letters, digits or `_./-`, outside `rpctl/`. Values are 1 to 512 printable UTF-8 bytes. Every seed or changed topic must be listed. The independent final revision must be known before the run. This adapter assigns revisions by arrival order starting after the base; it cannot prove business sequence numbers, global completeness or freshness on its own.
* The local Unix socket is in a private directory, not a network listener. The adapter uses a **new clean broker connection for each write**, not a transparent persistent-session proxy. It submits the client's unchanged CONNECT and PUBLISH bytes over the QNX guest's loopback. It checks and flushes the exact client frame and matching broker PUBACK before forwarding that reply. No acknowledgement is inferred from intent or a send call. Unsupported input, missing frames, incomplete sessions and failed persistence checks produce no usable source contract.
* Both QEMU runs use isolated snapshots with no network adapter. A positive retained control must arrive in each subscription session. Absence is bounded to a two second guest observation. The profiles, app, host and recording environment are trusted. The hashes detect changed records against externally kept pins; they do not prove authorship. No production deployment, live rollback, customer state, queued session recovery or general losslessness is implied.
