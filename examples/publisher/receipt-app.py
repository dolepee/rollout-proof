"""A small Eclipse Paho publisher. It knows no verdict, journal or serial format."""
import sys
from paho.mqtt import client as mqtt

# One clean MQTT 3.1.1 session with only a local Unix socket as its endpoint.
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="deskApp",
                     transport="unix", protocol=mqtt.MQTTv311, clean_session=True,
                     reconnect_on_failure=False)
client.connect(sys.argv[1], keepalive=60)
client.loop_start()
writes = [
    ("station/label/device", "head-B"),
    ("station/receipt/translation", '{"locale":"fr_CA","line":"Merci de votre visite. Conservez le reçu et vérifiez le numéro du comptoir indiqué sur votre billet avant le départ."}'),
    ("station/banner", b""),   # retained deletion
    ("station/label/device", "head-C"),
]
try:
    for topic, value in writes:
        info = client.publish(topic, value, qos=1, retain=True)
        info.wait_for_publish(timeout=12)
        if not info.is_published():
            raise SystemExit("No matching MQTT acknowledgement")
        print("Publisher received PUBACK", info.mid, topic, flush=True)
finally:
    client.disconnect()
    client.loop_stop()
