import json, os, sqlite3, threading, time, uuid
from collections import deque
from datetime import timedelta

import paho.mqtt.client as mqtt

from core import ON_T, OFF_T, WINDOW, OFF_N, MAX_AGE_S, DEVICE_ID, ZONES, utc_now, iso, parse_ts, step, validate_event, ack_outcome

USER = os.environ["AIO_USER"]
KEY = os.environ["AIO_KEY"]
DB_PATH = "noise.db"
MAX_MSG_BYTES = 2048

# Правило (можна міняти для демонстрації)
CMD_TTL_S = 10               # час очікування ACK

T_TEL = f"{USER}/feeds/telemetry"
T_ACK = f"{USER}/feeds/ack"
T_CMD = f"{USER}/feeds/command"
T_STATE = f"{USER}/feeds/state"

lock = threading.RLock()
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.executescript("""
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY, device_id TEXT NOT NULL,
  observed_at TEXT NOT NULL, received_at TEXT NOT NULL,
  metric TEXT NOT NULL, zone TEXT NOT NULL, value REAL NOT NULL,
  unit TEXT NOT NULL, source TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_dev_time ON events(device_id, observed_at);
CREATE TABLE IF NOT EXISTS commands (
  command_id TEXT PRIMARY KEY, device_id TEXT NOT NULL,
  action TEXT NOT NULL, status TEXT NOT NULL,
  issued_at TEXT NOT NULL, expires_at TEXT NOT NULL, ack_at TEXT);
CREATE TABLE IF NOT EXISTS zone_state (
  zone TEXT PRIMARY KEY, on_flag INTEGER NOT NULL,
  low INTEGER NOT NULL, buf TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rejected (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
  reason TEXT NOT NULL, raw TEXT);
""")
db.commit()


# --- стан зон (відновлюється з БД після перезапуску) ---
zones = {z: {"on": False, "low": 0, "buf": deque(maxlen=WINDOW)} for z in ZONES}
for z, on, low, buf in db.execute("SELECT zone, on_flag, low, buf FROM zone_state"):
    if z in zones:
        zones[z] = {"on": bool(on), "low": low, "buf": deque(json.loads(buf), maxlen=WINDOW)}


def any_on():
    return any(zones[z]["on"] for z in ZONES)


def save_zone(zone):
    s = zones[zone]
    db.execute("INSERT OR REPLACE INTO zone_state VALUES (?,?,?,?)",
               (zone, int(s["on"]), s["low"], json.dumps(list(s["buf"]))))


def reject(reason, raw):
    text = raw.decode(errors="ignore")[:300] if isinstance(raw, bytes) else str(raw)[:300]
    with lock:
        db.execute("INSERT INTO rejected(at, reason, raw) VALUES (?,?,?)", (iso(utc_now()), reason, text))
        db.commit()
    print("REJECTED:", reason)


def unwrap(payload):
    obj = json.loads(payload.decode())
    if isinstance(obj, dict) and "value" in obj and "event_id" not in obj and "command_id" not in obj:
        v = obj["value"]
        obj = json.loads(v) if isinstance(v, str) else v
    return obj


last_state_json = None


def publish_state():
    global last_state_json
    row = db.execute("SELECT command_id, action, status FROM commands "
                     "ORDER BY issued_at DESC, rowid DESC LIMIT 1").fetchone()
    st = {"indicator": "on" if any_on() else "off",
          "zones": {z: ("alarm" if zones[z]["on"] else "ok") for z in ZONES},
          "last_command": {"id": row[0], "action": row[1], "status": row[2]} if row else None}
    s = json.dumps(st)
    if s != last_state_json:               # шлемо лише при зміні (ліміт 30 точок/хв)
        last_state_json = s
        client.publish(T_STATE, json.dumps({"value": s}))


def send_command(action):
    cid = "cmd-" + uuid.uuid4().hex[:8]
    issued = utc_now()
    expires = issued + timedelta(seconds=CMD_TTL_S)
    db.execute("INSERT INTO commands VALUES (?,?,?,?,?,?,NULL)",
               (cid, DEVICE_ID, action, "created", iso(issued), iso(expires)))
    db.commit()
    payload = {"command_id": cid, "action": action,
               "issued_at": iso(issued), "expires_at": iso(expires)}
    client.publish(T_CMD, json.dumps(payload), qos=1)
    db.execute("UPDATE commands SET status='sent' WHERE command_id=?", (cid,))
    db.commit()
    print(f"COMMAND {cid}: {action} (sent)")


def on_telemetry(raw):
    if len(raw) > MAX_MSG_BYTES:
        reject("message too large", raw)
        return
    try:
        e = unwrap(raw)
        validate_event(e)
    except Exception as ex:
        reject(str(ex), raw)
        return
    with lock:
        cur = db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?)",
                         (e["event_id"], e["device_id"], e["observed_at"], iso(utc_now()),
                          e["metric"], e["zone"], float(e["value"]), e["unit"], e["source"]))
        if cur.rowcount == 0:
            db.commit()
            print("DUPLICATE ignored:", e["event_id"])
            return
        was_on = any_on()
        step(zones[e["zone"]], float(e["value"]))
        save_zone(e["zone"])
        db.commit()
        print(f"event {e['zone']} {e['value']}  zones="
              f"{ {z: zones[z]['on'] for z in ZONES} }")
        if any_on() and not was_on:
            send_command("indicator_on")
        elif was_on and not any_on():
            send_command("indicator_off")
        publish_state()


def on_ack(raw):
    if len(raw) > MAX_MSG_BYTES:
        reject("message too large", raw)
        return
    try:
        a = unwrap(raw)
        cid, status = str(a["command_id"]), str(a["status"])
        if a.get("device_id") != DEVICE_ID:
            raise ValueError("unknown device_id in ack")
        if status != "applied":
            raise ValueError("unsupported ack status")
    except Exception as ex:
        reject("bad ack: " + str(ex), raw)
        return
    with lock:
        row = db.execute("SELECT status, expires_at FROM commands WHERE command_id=?",
                         (cid,)).fetchone()
        if row is None:
            print("ACK for unknown command (manual?):", cid)
            return
        new = ack_outcome(row[0], utc_now(), row[1])
        if new is None:
            return
        db.execute("UPDATE commands SET status=?, ack_at=? WHERE command_id=?",
                   (new, iso(utc_now()), cid))
        db.commit()
        print(f"ACK {cid}: {new}")
        publish_state()


def watchdog():
    while True:
        time.sleep(1)
        with lock:
            rows = db.execute("SELECT command_id FROM commands "
                              "WHERE status IN ('created','sent') AND expires_at < ?",
                              (iso(utc_now()),)).fetchall()
            for (cid,) in rows:
                db.execute("UPDATE commands SET status='unknown' WHERE command_id=?", (cid,))
                print(f"TIMEOUT {cid}: status unknown")
            if rows:
                db.commit()
                publish_state()


def on_connect(c, u, f, rc, props=None):
    print("MQTT connected:", rc)
    c.subscribe(T_TEL)
    c.subscribe(T_ACK)


def on_message(c, u, msg):
    if msg.topic == T_TEL:
        on_telemetry(msg.payload)
    elif msg.topic == T_ACK:
        on_ack(msg.payload)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(USER, KEY)
client.on_connect = on_connect
client.on_message = on_message
client.tls_set()
client.connect("io.adafruit.com", 8883, 60)
threading.Thread(target=watchdog, daemon=True).start()
with lock:
    publish_state()
client.loop_forever()