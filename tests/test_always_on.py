import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import train_alerts as ta  # noqa: E402

UK = ta.UK


def at(day, hh, mm=0):
    return datetime(2026, 12, day, hh, mm, tzinfo=UK)


def boards(*times):
    """read(line) -> both boards of the line with these departures (None = can't be read)."""
    return lambda line: [({}, None if times == (None,) else [(t, 0) for t in times])] * 2


class NightPauseTests(unittest.TestCase):
    def test_keeps_checking_while_trains_still_run(self):
        state = {}
        self.assertFalse(ta.night_paused(state, at(23, 0, 20), boards(at(23, 0, 41))))
        self.assertNotIn("_night_off", state)

    def test_pauses_once_last_trains_gone(self):
        state = {}
        # only tomorrow morning's first trains left on the boards
        self.assertTrue(ta.night_paused(state, at(23, 1, 5), boards(at(23, 5, 2))))
        self.assertTrue(ta.night_paused(state, at(23, 1, 6), boards(at(23, 1, 30))))  # stays paused

    def test_boards_not_read_pause_from_2am(self):
        state = {}
        self.assertFalse(ta.night_paused(state, at(23, 1, 0), boards(None)))
        self.assertTrue(ta.night_paused(state, at(23, 2, 0), boards(None)))

    def test_new_night_starts_unpaused(self):
        state = {"_night_off": "2026-12-22"}
        self.assertFalse(ta.night_paused(state, at(23, 0, 10), boards(at(23, 0, 30))))


def no_rest(_t):
    return None


class HeartbeatTests(unittest.TestCase):
    def test_regular_check(self):
        now = at(22, 14, 0)
        self.assertEqual(ta.heartbeat_checks(now, no_rest), [(now + timedelta(minutes=50), now)])

    def test_no_down_text_at_night(self):
        [(deliver, since)] = ta.heartbeat_checks(at(22, 23, 30), no_rest)
        self.assertEqual((deliver, since), (at(23, 7, 30), at(23, 6, 35)))

    def test_no_down_text_over_shabbat(self):
        rest = lambda t: "Shabbat" if at(25, 16, 0) <= t < at(26, 17, 30) else None  # noqa: E731
        [(deliver, since)] = ta.heartbeat_checks(at(25, 15, 30), rest)
        self.assertEqual((deliver, since), (at(26, 18, 30), at(26, 17, 35)))

    def test_pings_every_15_minutes_and_books_each_check_once(self):
        os.environ["NTFY_TOPIC"] = "test"
        sent, state = [], {}
        send = lambda body, headers: sent.append((body.split()[0], headers.get("X-At")))  # noqa: E731
        ta.heartbeat(state, at(22, 14, 0), False, send=send)
        ta.heartbeat(state, at(22, 14, 5), False, send=send)  # too soon
        self.assertEqual([b for b, _ in sent], ["PING", "CHECK"])
        sent.clear()
        ta.heartbeat(state, at(25, 18, 0), False, rest="Shabbat", send=send)  # no PING over Shabbat
        self.assertNotIn("PING", [b for b, _ in sent])
        del os.environ["NTFY_TOPIC"]


if __name__ == "__main__":
    unittest.main()
