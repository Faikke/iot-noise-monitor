import json, os, re, sys, threading, time, uuid
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import serial

USER = os.environ["AIO_USER"]
KEY = os.environ["AIO_KEY"]
PORT = "rfc2217://localhost:4000"
DEVICE_ID = "noise-01"

T_TEL = f"{USER}/feeds/telemetry"
T_CMD = f"{USER}/feeds/command"
T_ACK = f"{USER}/feeds/ack"
T_ZONE = {"A": f"{USER}/feeds/noise-a", "B": f"{USER}/feeds/noise-b"}

lock = threading.Lock()
ser = serial.serial_for_url(PORT, baudrate=115200, timeout=1)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def on_connect(c, u, f, rc, props=None):
    print("MQTT connected:", rc)
    c.subscribe(T_CMD)


def on_message(c, u, msg):
    try:
        cmd = json.loads(msg.payload.decode())
        cid = str(cmd["command_id"])
        bit = {"indicator_on": "1", "indicator_off": "0"}[cmd["action"]]
        exp = cmd.get("expires_at")
        if exp and datetime.fromisoformat(exp.replace("Z", "+00:00")) < datetime.now(timezone.utc):
            print("command expired:", cid)
            return
        with lock:
            ser.write(f"C,{cid},{bit}\n".encode())
        print("-> command sent:", cid, bit)
    except Exception as e:
        print("bad command:", e)


def read_stdin():
    for raw in sys.stdin:
        command = raw.strip()
        if command == "AUTO":
            with lock:
                ser.write(b"AUTO\n")
            print("[DIAG] Auto ADC mode requested")
            continue

        match = re.fullmatch(r"(A|B)=((?:\d+(?:\.\d*)?|\.\d+))", command)
        if match is None:
            print("[DIAG] Invalid command")
            continue
        value = float(match.group(2))
        if not 0 <= value <= 100:
            print("[DIAG] Invalid value")
            continue
        with lock:
            ser.write((command + "\n").encode())
        print("[DIAG] Command sent:", command)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(USER, KEY)
client.on_connect = on_connect
client.on_message = on_message
client.tls_set()
client.connect("io.adafruit.com", 8883, 60)
client.loop_start()
threading.Thread(target=read_stdin, daemon=True).start()

while True:
    raw = ser.readline().decode(errors="ignore").strip()
    if not raw:
        continue
    if raw.startswith("[DIAG]"):
        print(raw)
        continue
    p = raw.split(",")
    if p[0] == "S" and len(p) == 4 and p[2] in ("A", "B"):
        try:
            value = float(p[3])
        except ValueError:
            continue
        if not 0 <= value <= 100:
            continue
        event = {
            "schema_version": 1,
            "event_id": str(uuid.uuid4()),
            "device_id": DEVICE_ID,
            "observed_at": now(),
            "metric": "sound_index",
            "zone": p[2],
            "value": value,
            "unit": "index",
            "source": "simulated",
        }
        info = client.publish(T_TEL, json.dumps({"value": json.dumps(event)}), qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            print("telemetry publish failed:", info.rc)
        client.publish(T_ZONE[p[2]], value)
        print("->", event["zone"], value)
    elif p[0] == "A" and len(p) == 3:
        ack = {"command_id": p[1], "device_id": DEVICE_ID, "status": p[2], "ack_at": now()}
        info = client.publish(T_ACK, json.dumps(ack), qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            print("ack publish failed:", info.rc)
        print("-> ack:", p[1])
