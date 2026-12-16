import json, os, sys, time, uuid
from datetime import datetime, timezone
import paho.mqtt.client as mqtt

USER = os.environ["AIO_USER"]
KEY = os.environ["AIO_KEY"]
TOPIC = f"{USER}/feeds/telemetry"
T_CMD = f"{USER}/feeds/command"
T_ACK = f"{USER}/feeds/ack"
acked = set()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ev(**kw):
    e = {"schema_version": 1, "event_id": str(uuid.uuid4()), "device_id": "noise-01",
         "observed_at": now(), "metric": "sound_index", "zone": "A",
         "value": 50.0, "unit": "index", "source": "simulated"}
    e.update(kw)
    return e


def on_connect(cl, u, f, rc, props=None):
    cl.subscribe(T_CMD)


def on_message(cl, u, msg):
    # test agent: confirms commands like the firmware does (disable with --noack)
    if "--noack" in sys.argv:
        return
    try:
        cid = str(json.loads(msg.payload.decode())["command_id"])
    except Exception:
        return
    if cid in acked:
        return
    acked.add(cid)
    ack = {"command_id": cid, "device_id": "noise-01", "status": "applied", "ack_at": now()}
    cl.publish(T_ACK, json.dumps(ack))
    print("test agent ACK:", cid)


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
c.username_pw_set(USER, KEY)
c.on_connect = on_connect
c.on_message = on_message
c.tls_set()
c.connect("io.adafruit.com", 8883, 60)
c.loop_start()


def send(e, pause=3):
    c.publish(TOPIC, json.dumps({"value": json.dumps(e)})).wait_for_publish()
    print("sent:", e["zone"], e["value"], e["event_id"])
    time.sleep(pause)


mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode == "bad":
    send(ev(value="loud"))
    send(ev(unit="dB"))
    send(ev(device_id="other"))
    send(ev(value=150))
    send(ev(observed_at="2020-01-01T00:00:00Z"))
elif mode == "dup":
    e = ev(value=20.0)
    send(e)
    send(e)
elif mode == "burst":
    for _ in range(4):
        send(ev(value=90.0))
elif mode == "scenario":
    A = [30, 32, 31, 33, 30, 32, 31, 29, 33, 30,
         60, 65, 70, 75, 72, 68, 74, 70, 71, 69, 73, 70,
         20, 22, 21, 20, 19, 20, 21, 20, 22, 20]
    for i, v in enumerate(A):
        ea = ev(zone="A", value=float(v))
        send(ea)
        if i == 6:
            send(ea)                       # duplicate event_id
            send(ev(zone="A", value="loud"))  # invalid value
        if i == 16:
            print("gap 20 s (missing events)")
            time.sleep(20)
        send(ev(zone="B", value=float(28 + i % 5)))
else:
    print("usage: python tools/inject.py bad|dup|burst|scenario [--noack]")
time.sleep(3)
c.loop_stop()
