import sys
from paho.mqtt import client as mqtt
desk=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="QueueDesk",
                 transport="unix",protocol=mqtt.MQTTv311,clean_session=True,reconnect_on_failure=False)
desk.connect(sys.argv[1],keepalive=60)
desk.loop_start()
try:
    for k,v in [("counter/a","standard"),("counter/b","express")]:
        handle=desk.publish(k,v,qos=1,retain=True)
        handle.wait_for_publish(timeout=12)
        if not handle.is_published(): raise SystemExit(1)
finally:
    desk.disconnect()
    desk.loop_stop()
