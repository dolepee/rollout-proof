# Rehearse a Mosquitto upgrade and rollback on QNX 8

An MQTT broker can keep the last message for a topic so future subscribers can retrieve it. This exercise follows one retained message across a real Eclipse Mosquitto upgrade. It also checks what an older broker does with a database already saved by the newer broker.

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
bash run-image.sh build/qemu-mqtt/output
python3 verify-report.py build/qemu-mqtt/output/evidence.log \
    --require-reviewed --require-provenance --html rollout-report.html
```

The same Rollout Proof binary runs the fixture suite and the MQTT example. In the MQTT trial, the adapter publishes one retained message, stops the broker so it writes the database, and checks that a subscriber gets the exact original payload after a restart. The plan tries both orders of replacing the broker and switching the subscriber's MQTT protocol. Each candidate has independent scratch data.

To run just this example in the booted guest, use `ROLLOUT_SCRATCH=/data /system/rollout-proof/bin/rollout-proof plan /system/rollout-proof/workloads/mqtt.conf`. Exit 2 is the expected release verdict for the tested downgrade.

## Read the decision

In the upgrade trials, the newer broker should load a format-3 database and deliver the original message. The rollback trials seed a format-4 database with the newer broker. The older broker should exit with an unsupported-format error. The adapter records both the older broker's exit and the subscriber's missing delivery. Changing subscriber protocol first cannot repair the database.

`saved_db_format` comes from the real database header and `retained_match` comes from MQTT delivery. Check the raw `mqtt` observations in `rollout-report.html` to distinguish a stored-format failure from a transport failure. The [captured QNX run](../../evidence/qnx-8.0.0-hardened.txt) includes both verified upgrade orders and both blocked rollback orders.

The [upstream Mosquitto documentation](https://mosquitto.org/man/mosquitto-conf-5.html) describes how the built-in persistence format can change between releases. The [QNX ports build instructions](https://github.com/qnx-ports#build-examples) describe the QNX SDK build environment.
