import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import train_alerts
from train_alerts import UK, hold_recoveries, morning_due

NOW = datetime(2026, 11, 2, 10, 4, tzinfo=UK)
BAD = {"name": "c2c", "ok": False, "summary": "Severe disruption", "reasons": ["Lines blocked."]}
GOOD = {"name": "c2c", "ok": True, "summary": "Good Service", "reasons": []}


class HoldRecoveriesTests(unittest.TestCase):
    def test_brief_good_service_is_held(self):
        current = hold_recoveries({"c2c": BAD}, {"c2c": dict(GOOD)}, NOW)
        self.assertFalse(current["c2c"]["ok"])
        self.assertEqual(train_alerts.build_messages({"c2c": BAD}, current), [])
        # Disrupted again two minutes later: nothing to send either.
        again = hold_recoveries(current, {"c2c": dict(BAD)}, NOW + timedelta(minutes=2))
        self.assertEqual(train_alerts.build_messages(current, again), [])

    def test_good_service_after_15_minutes_is_sent(self):
        previous = {"c2c": BAD}
        for minutes in range(train_alerts.RECOVER_MINUTES + 1):
            current = hold_recoveries(previous, {"c2c": dict(GOOD)}, NOW + timedelta(minutes=minutes))
            messages = train_alerts.build_messages(previous, current)
            if minutes < train_alerts.RECOVER_MINUTES:
                self.assertEqual(messages, [], minutes)
            previous = current
        self.assertEqual(messages, ["c2c: back to Good Service."])

    def test_24_dec_flapping_sends_alert_and_one_all_clear(self):
        # Disrupted, good for 12 minutes, disrupted again, then good for good.
        previous = {"c2c": BAD}
        sent = []
        readings = [GOOD] * 12 + [BAD] * 40 + [GOOD] * 20
        for minutes, reading in enumerate(readings):
            current = hold_recoveries(previous, {"c2c": dict(reading)}, NOW + timedelta(minutes=minutes))
            sent += train_alerts.build_messages(previous, current)
            previous = current
        self.assertEqual(sent, ["c2c: back to Good Service."])


class MorningTests(unittest.TestCase):
    def test_due_once_in_the_hour_after(self):
        at = datetime(2026, 11, 2, 6, 30, tzinfo=UK)
        self.assertFalse(morning_due(at - timedelta(minutes=1), None, "06:30"))
        self.assertTrue(morning_due(at, None, "06:30"))
        self.assertFalse(morning_due(at, "2026-11-02", "06:30"))
        self.assertFalse(morning_due(at + timedelta(hours=3), None, "06:30"))  # e.g. a restart at lunch
        self.assertFalse(morning_due(at, None, ""))

    def test_text_only_for_disrupted_lines(self):
        state = {"c2c": BAD, "suffragette": dict(GOOD, name="Suffragette"), "_weekly": "x"}
        with mock.patch.object(train_alerts.live_trains, "check", return_value="WCF to BKG: 06:47 on time."), \
             mock.patch.object(train_alerts, "send_all") as send:
            train_alerts.send_morning(state, dry_run=True)
        text = send.call_args[0][0][0]
        self.assertTrue(text.startswith("Morning update: c2c: Severe disruption"), text)
        self.assertNotIn("Suffragette", text)
        self.assertTrue(text.endswith("Text back \"Traincliff\" for the current status and more details."))
        self.assertNotIn("live", state["c2c"])

    def test_no_text_for_a_disruption_already_texted_this_morning(self):
        now = datetime(2026, 12, 18, 6, 30, tzinfo=UK)
        state = {"suffragette": {"name": "Suffragette", "ok": False, "summary": "Reduced Service",
                                 "reasons": [], "alerted": "2026-12-18T05:45:00+00:00"}}
        with mock.patch.object(train_alerts, "send_all") as send:
            train_alerts.send_morning(state, dry_run=True, now=now)
        send.assert_not_called()
        state["suffragette"]["alerted"] = "2026-12-17T16:00:00+00:00"  # started yesterday
        with mock.patch.object(train_alerts, "send_all") as send:
            train_alerts.send_morning(state, dry_run=True, now=now)
        send.assert_called_once()

    def test_no_morning_text_for_planned_works(self):
        # 28 Dec: "Morning update: Suffragette: Part Closure, Reduced Service." for a closure
        # already texted with its days on the 27th.
        now = datetime(2026, 12, 28, 6, 30, tzinfo=UK)
        part = ("Sunday 27, Monday 28 and Tuesday 29 December, no service between Woodgrange Park "
                "and Barking Riverside.")
        reduced = ("Sunday 27, Monday 28 and Tuesday 29 December, a reduced service operates between "
                   "Gospel Oak and Woodgrange Park.")
        suff = {"name": "Suffragette", "ok": False, "summary": "Part Closure, Reduced Service",
                "reasons": [part, reduced], "alerted": "2026-12-27T07:00:00+00:00"}
        closure = {"name": "Suffragette", "ok": False, "summary": "Planned Closure", "reasons": ["No service."],
                   "alerted": "2026-12-24T18:00:00+00:00"}
        for status in (suff, closure):
            with mock.patch.object(train_alerts, "send_all") as send:
                train_alerts.send_morning({"suffragette": status}, dry_run=True, now=now)
            send.assert_not_called()
        # Planned works plus a problem today: still texted
        suff["reasons"].append("Severe delays due to a signal failure at Gospel Oak.")
        with mock.patch.object(train_alerts, "send_all") as send:
            train_alerts.send_morning({"suffragette": suff}, dry_run=True, now=now)
        send.assert_called_once()

    def test_alerted_time_is_kept_while_disrupted(self):
        bad = {"name": "c2c", "ok": False, "summary": "Minor disruption", "reasons": []}
        first = {"c2c": dict(bad)}
        train_alerts.build_messages({"c2c": dict(bad, ok=True)}, first, datetime(2026, 12, 17, 16, 0, tzinfo=UK))
        later = {"c2c": dict(bad)}
        train_alerts.build_messages(first, later, datetime(2026, 12, 18, 6, 0, tzinfo=UK))
        self.assertEqual(later["c2c"]["alerted"], "2026-12-17T16:00:00+00:00")

    def test_no_text_when_all_good(self):
        with mock.patch.object(train_alerts, "send_all") as send:
            train_alerts.send_morning({"c2c": GOOD}, dry_run=True)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class OneTextPerDisruptionTests(unittest.TestCase):
    SUFF = {"name": "Suffragette", "ok": False, "summary": "Minor Delays, Part Closure",
            "reasons": ["No service between South Tottenham and Barking Riverside."]}

    def test_start_is_texted_once_with_how_to_get_updates(self):
        good = {"suffragette": dict(self.SUFF, ok=True)}
        first = train_alerts.build_messages(good, {"suffragette": dict(self.SUFF)}, NOW)
        self.assertEqual(len(first), 1)
        self.assertEqual(first, ["Suffragette: Minor Delays, Part Closure - Text back \"Traincliff\" for the current status and more details."])
        changed = dict(self.SUFF, summary="Part Suspended", reasons=["Something completely new happened."])
        self.assertEqual(train_alerts.build_messages({"suffragette": dict(self.SUFF)},
                                                     {"suffragette": changed}, NOW + timedelta(hours=1)), [])

    def test_c2c_alert_has_its_headline(self):
        c2c = {"name": "c2c", "ok": False, "summary": "Minor disruption", "reasons": ["long text"],
               "titles": ["Cancellations to services on all routes"]}
        msgs = train_alerts.build_messages({"c2c": dict(c2c, ok=True)}, {"c2c": c2c}, NOW)
        self.assertEqual(msgs, ["c2c: Minor disruption. Cancellations to services on all routes - Text back \"Traincliff\" for the current status and more details."])

    def test_back_to_good_service_is_texted(self):
        msgs = train_alerts.build_messages({"suffragette": dict(self.SUFF)},
                                           {"suffragette": dict(self.SUFF, ok=True)}, NOW)
        self.assertEqual(msgs, ["Suffragette: back to Good Service."])


