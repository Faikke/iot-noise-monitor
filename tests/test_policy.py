import os, sqlite3, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import (
    ack_outcome,
    apply_event_if_new,
    new_zone,
    step,
    validate_event,
    utc_now,
    iso,
)
from datetime import timedelta


def feed(values):
    s = new_zone()
    for v in values:
        step(s, v)
    return s


def good(**kw):
    e = {"schema_version": 1, "event_id": "e1", "device_id": "noise-01",
         "observed_at": iso(utc_now()), "metric": "sound_index", "zone": "A",
         "value": 50.0, "unit": "index", "source": "simulated"}
    e.update(kw)
    return e


class TestRule(unittest.TestCase):
    def test_below_threshold_no_alarm(self):
        self.assertFalse(feed([30, 31, 32, 33])["on"])

    def test_boundary_exact_threshold(self):
        self.assertFalse(feed([40, 40, 40, 40])["on"])

    def test_alarm_on_above_threshold(self):
        self.assertTrue(feed([50, 50, 50, 50])["on"])

    def test_hysteresis_off_needs_two_windows(self):
        s = feed([50, 50, 50, 50])
        step(s, 10); self.assertTrue(s["on"])
        step(s, 10); self.assertTrue(s["on"])
        step(s, 10); self.assertFalse(s["on"])


class TestValidation(unittest.TestCase):
    def test_valid_event_accepted(self):
        validate_event(good())

    def test_text_value_rejected(self):
        with self.assertRaises(ValueError):
            validate_event(good(value="loud"))

    def test_unknown_unit_rejected(self):
        with self.assertRaises(ValueError):
            validate_event(good(unit="dB"))

    def test_out_of_range_rejected(self):
        with self.assertRaises(ValueError):
            validate_event(good(value=150))

    def test_wrong_device_rejected(self):
        with self.assertRaises(ValueError):
            validate_event(good(device_id="other"))

    def test_stale_event_rejected(self):
        old = iso(utc_now() - timedelta(minutes=10))
        with self.assertRaises(ValueError):
            validate_event(good(observed_at=old))


class TestDedup(unittest.TestCase):
    def test_duplicate_event_id_ignored(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE events (event_id TEXT PRIMARY KEY, value REAL)")
        s = new_zone()

        self.assertTrue(apply_event_if_new(db, "x", 50.0, s))
        self.assertFalse(apply_event_if_new(db, "x", 50.0, s))
        self.assertEqual(list(s["buf"]), [50.0])
        self.assertFalse(s["on"])


class TestAckOutcome(unittest.TestCase):
    def test_ack_on_time_applied(self):
        now = utc_now()
        expires_at = iso(now + timedelta(seconds=10))
        for status in ("sent", "created"):
            with self.subTest(status=status):
                self.assertEqual(ack_outcome(status, now, expires_at), "applied")

    def test_ack_late_after_expiry_or_unknown(self):
        now = utc_now()
        expires_at = iso(now - timedelta(seconds=10))
        for status in ("sent", "unknown"):
            with self.subTest(status=status):
                self.assertEqual(
                    ack_outcome(status, now, expires_at),
                    "applied_late",
                )

    def test_ack_duplicate_ignored(self):
        now = utc_now()
        expires_at = iso(now + timedelta(seconds=10))
        for status in ("applied", "applied_late"):
            with self.subTest(status=status):
                self.assertIsNone(ack_outcome(status, now, expires_at))


if __name__ == "__main__":
    unittest.main()
