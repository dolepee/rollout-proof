#!/bin/sh
set -eu
base=/system/rollout-proof
bin=$base/bin
sha=$bin/verify-sha
printf 'MQTT_RECOVERY_TARGET=%s\n' "$(uname -srm)"
for binary in rollout-proof mosquitto-v1 mosquitto-v2 rollout-mqtt-recovery; do
    digest=$("$sha" dgst -sha256 "$bin/$binary")
    printf 'MQTT_RECOVERY_BINARY_%s=%s\n' "$binary" "${digest##* }"
done
if ! ifconfig lo0 inet 127.0.0.1 up; then
    printf 'MQTT_RECOVERY_QNX_STATUS=1\n'
    exit 1
fi
status=0
ROLLOUT_SCRATCH=/data "$bin/rollout-proof" gate "$base/workloads/mqtt-recovery.conf" \
    upgrade handoff checkpoint attempt-rollback recover || status=$?
printf 'MQTT_RECOVERY_QNX_STATUS=%s\n' "$status"
exit "$status"
