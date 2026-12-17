from collections import deque
from datetime import datetime, timezone

ON_T, OFF_T = 40.0, 35.0
WINDOW, OFF_N = 4, 2
MAX_AGE_S = 120
DEVICE_ID = "noise-01"
ZONES = ("A", "B")


def utc_now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("no timezone")
    return dt


def new_zone():
    return {"on": False, "low": 0, "buf": deque(maxlen=WINDOW)}


def step(s, value):
    s["buf"].append(value)
    if len(s["buf"]) < WINDOW:
        return
    avg = sum(s["buf"]) / WINDOW
    if not s["on"]:
        if avg > ON_T:
            s["on"], s["low"] = True, 0
    else:
        s["low"] = s["low"] + 1 if avg < OFF_T else 0
        if s["low"] >= OFF_N:
            s["on"], s["low"] = False, 0


def validate_event(e):
    if not isinstance(e, dict):
        raise ValueError("not an object")
    if e.get("schema_version") != 1:
        raise ValueError("bad schema_version")
    for k in ("event_id", "device_id", "observed_at", "metric", "zone", "unit", "source"):
        if not isinstance(e.get(k), str):
            raise ValueError(f"missing or invalid {k}")
    if len(e["event_id"]) > 64:
        raise ValueError("event_id too long")
    if e["device_id"] != DEVICE_ID:
        raise ValueError("unknown device_id")
    if e["metric"] != "sound_index" or e["unit"] != "index":
        raise ValueError("bad metric or unit")
    if e["zone"] not in ZONES:
        raise ValueError("bad zone")
    if e["source"] not in ("simulated", "modeled_adc", "sensor"):
        raise ValueError("bad source")
    v = e.get("value")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("value is not a number")
    if not 0 <= v <= 100:
        raise ValueError("value out of range")
    try:
        age = (utc_now() - parse_ts(e["observed_at"])).total_seconds()
    except Exception:
        raise ValueError("bad observed_at")
    if age > MAX_AGE_S:
        raise ValueError("stale event")
    if age < -30:
        raise ValueError("event from the future")


def ack_outcome(current_status, now, expires_at):
    """New command status when an ACK arrives, or None if nothing changes."""
    if current_status in ("applied", "applied_late"):
        return None
    if current_status in ("created", "sent") and now <= parse_ts(expires_at):
        return "applied"
    return "applied_late"


def apply_event_if_new(db, event_id, value, zone_state):
    cur = db.execute(
        "INSERT OR IGNORE INTO events (event_id, value) VALUES (?, ?)",
        (event_id, value),
    )
    if cur.rowcount == 0:
        return False
    step(zone_state, value)
    return True
