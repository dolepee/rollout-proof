# Verify a Mosquitto upgrade and recovery on QNX 8

Mosquitto 1.5.5 and 1.5.6 both passed their matched-version smoke checks on QNX. The upgrade worked, but 1.5.5 could no longer start after 1.5.6 had saved new data. In this codelab, you'll verify the release decision and recover both retained messages from the same database.

## Start with the recorded result

| Release decision | What the QNX guest observed |
| --- | --- |
| Approve the broker-first upgrade | Mosquitto 1.5.6 opened the format 3 database and delivered the retained message. The gate exited 0. |
| Block both rollback orders | After 1.5.6 saved format 4, 1.5.5 exited 1 and delivered no retained message. The gate exited 2. |
| Recover by restarting 1.5.6 | Two fresh subscribers received both exact messages, including one accepted after the upgrade. The database hash matched across the failed rollback and restart. |

To compare the old-backup alternative (one of two messages) with both branches above, run `python3 verify-recovery-choices.py` from the repository root. This checks the base capture and the separate archived backup comparison offline. [Evidence and limits](../../docs/recovery-choices.md).

From the repository root, verify the recorded run. Open `rollout-report.html` and select **Mosquitto** in the report navigation to inspect both gate receipts and the recovered payloads.

```sh
python3 verify-report.py evidence/qnx-8.0.0-clean-checkout.txt --require-mqtt --require-provenance \
    --mqtt-recovery evidence/qnx-8.0.0-mqtt-recovery.txt --html rollout-report.html
```

The native replay below uses the published Mosquitto 1.5.5 and 1.5.6 releases, which straddle a persistent database format change. Both brokers bind to loopback inside the QNX QEMU guest.

## Build the two brokers

Use an x86-64 Linux build host with QNX SDP 8.0 and the QNX SQLite Database package. The runtime host needs QEMU, Perl, and Python 3. From a clean Rollout Proof checkout, source the SDP environment and get the upstream source archives.

For a source-archive handoff, verify the supplied checksums and keep `source-commit.txt` beside the unpacked `source` directory. From inside `source`, run `export ROLLOUT_SOURCE_COMMIT="$(cat ../source-commit.txt)"` before building the guest. This supplies the build's provenance when the SDK host has no Git checkout. If that host is offline, download the two broker archives on a networked machine and transfer them to `build/mqtt-archives`.

```sh
. "$HOME/qnx800/qnxsdp-env.sh"
mkdir -p build/mqtt-archives
for version in 1.5.5 1.5.6; do
    curl --fail --location --proto '=https' \
        "https://mosquitto.org/files/source/mosquitto-$version.tar.gz" \
        --output "build/mqtt-archives/mosquitto-$version.tar.gz"
done
bash examples/mqtt/build-brokers.sh build/mqtt-archives build/mqtt-brokers
```

The build script checks the source archive hashes, compiles the unmodified broker sources, and places the two QNX executables under `build/mqtt-brokers`. Its Make flags use the QNX 8 socket and loader libraries.

## Run the rehearsal

```sh
ROLLOUT_MQTT_BROKERS="$PWD/build/mqtt-brokers" bash build-image.sh
bash run-image.sh build/qemu-mqtt/output --require-mqtt
python3 verify-report.py build/qemu-mqtt/output/evidence.log \
    --require-mqtt --require-provenance --html rollout-report.html
```

The same Rollout Proof binary runs the fixture suite and the MQTT example. In the MQTT trial, the adapter publishes one retained message, stops the broker so it writes the database, and checks that a subscriber gets the exact original payload after a restart. The plan tries both orders of replacing the broker and switching the subscriber's MQTT protocol. Each candidate has independent scratch data.

The runner boots QNX headlessly and runs both gates automatically. These are the commands it runs inside the guest.

```sh
base=/system/rollout-proof
export ROLLOUT_SCRATCH=/data
"$base/bin/rollout-proof" gate "$base/workloads/mqtt.conf" upgrade broker subscriber
"$base/bin/rollout-proof" gate "$base/workloads/mqtt.conf" rollback
```

To replay both gates on the same image, rerun `bash run-image.sh build/qemu-mqtt/output --require-mqtt` on the host. The fresh `evidence.log` records the decisions as `ROLLOUT_MQTT_GATE_` lines. The runner returns 0 after verifying the expected guest outcomes, including both gate receipts.

In the raw gate observations, `saved_db_format` comes from the database header and `retained_match` comes from MQTT delivery. [Recorded gate evidence](../../evidence/qnx-8.0.0-clean-checkout.txt)

## Recover after the rejected downgrade

The recovery guest reuses the checker and both broker binaries from the first guest. From the same checkout on the QNX build host, build the recovery image. Run it from the host where the QEMU runner can also read the first guest's evidence.

```sh
bash examples/mqtt/recovery/build-image.sh
bash run-image.sh build/qemu-mqtt-recovery/output --mqtt-recovery build/qemu-mqtt/output/evidence.log
python3 verify-report.py build/qemu-mqtt/output/evidence.log --require-mqtt --require-provenance \
    --mqtt-recovery build/qemu-mqtt-recovery/output/evidence.log --html rollout-report.html
```

When the build and run hosts differ, copy the three recovery image files and `evidence.adapter.sha256` together. The runner verifies the guest's checker, broker, and adapter hashes before keeping the capture.

The old broker acknowledges one retained message. The new broker acknowledges a second after the upgrade and saves both to its format-4 database. The old broker exits 1 when it attempts to open that file. The recovery gate verifies that restarting 1.5.6 on the same database restores both exact payloads to fresh subscribers. The path, device, inode, and SHA-256 match before the downgrade attempt, after rejection, before restart, and after recovery. Both publishes happen before the downgrade.

See the [recorded recovery run](../../evidence/qnx-8.0.0-mqtt-recovery.txt) and [adapter checksum](../../evidence/qnx-8.0.0-mqtt-recovery.adapter.sha256). The [README command](../../README.md#verify-the-clean-checkout-qnx-run) renders the combined report from the recorded captures.

The [upstream Mosquitto documentation](https://mosquitto.org/man/mosquitto-conf-5.html) describes how the built-in persistence format can change between releases. The [QNX ports build instructions](https://github.com/qnx-ports#build-examples) describe the QNX SDK build environment.
