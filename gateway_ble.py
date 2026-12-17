import asyncio, json, os, uuid
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from bleak import BleakClient, BleakScanner

USER = os.environ["AIO_USER"]
KEY = os.environ["AIO_KEY"]
DEVICE_ID = "noise-01"
BLE_NAME = "NoiseNode"
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
TEL_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"
CMD_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a9"
ACK_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26aa"

T_TEL = f"{USER}/feeds/telemetry"
T_CMD = f"{USER}/feeds/command"
T_ACK = f"{USER}/feeds/ack"
T_ZONE = {"A": f"{USER}/feeds/noise-a", "B": f"{USER}/feeds/noise-b"}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def main():
    loop = asyncio.get_running_loop()
    holder = {"client": None}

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
            bc = holder["client"]
            if bc is None or not bc.is_connected:
                print("BLE not connected, command dropped:", cid)
                return
            frame = f"C,{cid},{bit}\n".encode()
            asyncio.run_coroutine_threadsafe(bc.write_gatt_char(CMD_UUID, frame, response=True), loop)
            print("-> command sent (BLE):", cid, bit)
        except Exception as e:
            print("bad command:", e)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(USER, KEY)
    client.on_connect = on_connect
    client.on_message = on_message
    client.tls_set()
    client.connect("io.adafruit.com", 8883, 60)
    client.loop_start()

    def on_tel(_, data):
        p = data.decode(errors="ignore").strip().split(",")
        if p[0] == "S" and len(p) == 4 and p[2] in ("A", "B"):
            try:
                value = float(p[3])
            except ValueError:
                return
            if not 0 <= value <= 100:
                return
            event = {"schema_version": 1, "event_id": str(uuid.uuid4()), "device_id": DEVICE_ID,
                     "observed_at": now(), "metric": "sound_index", "zone": p[2],
                     "value": value, "unit": "index", "source": "sensor"}
            info = client.publish(T_TEL, json.dumps({"value": json.dumps(event)}), qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                print("telemetry publish failed:", info.rc)
            client.publish(T_ZONE[p[2]], value)
            print("->", p[2], value)

    def on_ack(_, data):
        p = data.decode(errors="ignore").strip().split(",")
        if p[0] == "A" and len(p) == 3:
            ack = {"command_id": p[1], "device_id": DEVICE_ID, "status": p[2], "ack_at": now()}
            info = client.publish(T_ACK, json.dumps(ack), qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                print("ack publish failed:", info.rc)
            print("-> ack:", p[1])

    def match(d, ad):
        return (ad.local_name == BLE_NAME) or (SERVICE_UUID in [u.lower() for u in ad.service_uuids])

    while True:
        print("scanning for", BLE_NAME, "...")
        dev = await BleakScanner.find_device_by_filter(match, timeout=10)
        if dev is None:
            continue
        try:
            async with BleakClient(dev) as bc:
                holder["client"] = bc
                print("BLE connected:", dev.address)
                await bc.start_notify(TEL_UUID, on_tel)
                await bc.start_notify(ACK_UUID, on_ack)
                while bc.is_connected:
                    await asyncio.sleep(1)
        except Exception as e:
            print("BLE error:", e)
        finally:
            holder["client"] = None
        print("BLE disconnected, retrying in 3 s")
        await asyncio.sleep(3)


asyncio.run(main())
