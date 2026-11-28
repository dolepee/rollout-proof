# Rehearse a Mosquitto upgrade and rollback on QNX 8

An MQTT broker can keep the last message for a topic so future subscribers can retrieve it. This exercise rehearses an Eclipse Mosquitto upgrade, tests a downgrade, and recovers two retained messages after the older broker refuses the database.

You will run the published Mosquitto 1.5.5 and 1.5.6 brokers. Those releases straddle a persistent database format change. The exercise uses historical releases inside a QNX QEMU guest, with the brokers bound to loopback.

## Build the two brokers

Use an x86-64 Linux build host with QNX SDP 8.0, the QNX SQLite Database package used by the full Rollout Proof suite, and an installation of QEMU for the runtime test. From the Rollout Proof checkout, source the SDP environment, then get the upstream source archives.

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

## Read the decision

In the upgrade trials, the newer broker loads a format-3 database and delivers the original message. The gate approves the tested broker-first order with exit 0. The rollback trials start from a format-4 database. The older broker rejects it and the subscriber receives no retained message. The rollback gate tests both orders and returns exit 2.

Open the Mosquitto section in `rollout-report.html` to see both gate decisions and their exit codes. In the raw observations, `saved_db_format` comes from the database header and `retained_match` comes from MQTT delivery. Use the [clean-checkout capture](../../evidence/qnx-8.0.0-clean-checkout.txt) to inspect the verified results without a fresh guest run.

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
