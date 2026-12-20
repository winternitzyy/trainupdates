import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import train_alerts  # noqa: E402


def suff(summary, *reasons):
    return {"name": "Suffragette", "ok": False, "summary": summary, "reasons": list(reasons)}


# Real TfL texts from the alerts sent since October.
OFF = [
    suff("Part Suspended", "No service between Barking and Barking Riverside while we fix a points failure at "
         "Barking. GOOD SERVICE on the rest of the line."),
    suff("Part Suspended", "No service between Gospel Oak and Upper Holloway while we fix a points failure at "
         "Gospel Oak. London Underground are accepting tickets via any reasonable route."),
    suff("Part Closure", "Sunday 18 October, no service between Barking and Barking Riverside, please use "
         "local London Buses services."),
    suff("Part Suspended", "No service between Barking Riverside and Barking due to an operational incident. "
         "GOOD SERVICE on the rest of the line."),
    suff("Reduced Service", "Monday 7, Tuesday 8, Wednesday 9, Thursday 10 and Friday 11 December, the 2303 train "
         "from Barking Riverside to Gospel Oak will terminate at Upper Holloway at 2338."),
]
ON = [
    suff("Suspended", "No service due to a signal system failure."),
    suff("Part Suspended, Severe Delays", "No service between South Tottenham and Gospel Oak and SEVERE DELAYS "
         "on the rest of the line while we fix a points failure at South Tottenham."),
    suff("Minor Delays, Part Suspended", "No service between Barking Riverside and Woodgrange Park, and MINOR "
         "DELAYS on the rest of the line due to an operational incident."),
    suff("Part Suspended", "No service between South Tottenham and Barking Riverside due to an operational "
         "incident. GOOD SERVICE on the rest of the line."),
    suff("Part Suspended, Severe Delays", "No service between Barking Riverside and Barking due to a late "
         "finish of engineering work. Severe Delays on the rest of the line."),
    suff("Part Suspended", "No service between Woodgrange Park and Barking Riverside."),
    suff("Reduced Service", "Tuesday 15 December, the 0548 train from Barking Riverside to Gospel Oak will not run."),
    suff("Reduced Service", "Monday 7 December, the 2303 train from Barking Riverside to Gospel Oak will terminate "
         "at Walthamstow Queen's Road."),  # stops before South Tottenham
    suff("Reduced Service", "Monday 7 December, the 0603 train from Gospel Oak to Barking Riverside will terminate "
         "at Woodgrange Park."),  # stops before Barking
    suff("Reduced Service, Part Suspended",
         "Monday 7 December, the 0548 train from Barking Riverside to Gospel Oak will not run.",
         "No service between Barking and Barking Riverside. GOOD SERVICE on the rest of the line."),
]


class StretchTests(unittest.TestCase):
    def test_problems_away_from_our_stretch(self):
        for status in OFF:
            self.assertTrue(train_alerts.suffragette_off_stretch(status), status["reasons"])

    def test_problems_on_our_stretch(self):
        for status in ON:
            self.assertFalse(train_alerts.suffragette_off_stretch(status), status["reasons"])

    def test_off_stretch_is_not_texted(self):
        current = train_alerts.our_stretch_only({"suffragette": dict(OFF[0])})
        self.assertTrue(current["suffragette"]["ok"])
        previous = {"suffragette": {"name": "Suffragette", "ok": True, "summary": "Good Service", "reasons": []}}
        self.assertEqual(train_alerts.build_messages(previous, current), [])


class ReducedServiceTests(unittest.TestCase):
    def short(self, reason, summary="Reduced Service"):
        return train_alerts.short_problem(suff(summary, reason), today=date(2026, 12, 14)).split(" - Text back")[0]

    def test_trains_not_running(self):
        self.assertEqual(self.short(
            "Tuesday 15, Wednesday 16, Thursday 17 and Friday 18 December, the 0548 train from Barking Riverside "
            "to Gospel Oak and the 0624 train from Gospel Oak to Barking Riverside will not run."),
            "Suffragette: Reduced Service. 05:48 and 06:24 trains not running Tue 15 - Fri 18 Dec")

    def test_train_terminating_early(self):
        self.assertEqual(self.short(
            "Monday 7, Tuesday 8, Wednesday 9, Thursday 10 and Friday 11 December, the 2303 train from Barking "
            "Riverside to Gospel Oak will terminate at Upper Holloway at 2338."),
            "Suffragette: Reduced Service. 23:03 train terminating at Upper Holloway Mon 7 - Fri 11 Dec")

    def test_other_reduced_service_is_status_only(self):
        self.assertEqual(self.short("Sunday 15 November, between 1315 and 1445, no service between Woodgrange "
                                    "Park and Barking Riverside."), "Suffragette: Reduced Service")

    def test_other_problems_are_status_only(self):
        self.assertEqual(self.short("No service due to a signal system failure.", "Suspended"),
                         "Suffragette: Suspended")


if __name__ == "__main__":
    unittest.main()


NOTICE = ("Tuesday 15, Wednesday 16, Thursday 17 and Friday 18 December, the 0548 train from Barking Riverside "
          "to Gospel Oak and the 0624 train from Gospel Oak to Barking Riverside will not run.")
GOOD = {"name": "Suffragette", "ok": True, "summary": "Good Service", "reasons": []}


def at(day, hhmm):
    return datetime(2026, 12, day, int(hhmm[:2]), int(hhmm[3:]), tzinfo=train_alerts.UK)


class PlannedNoticeTests(unittest.TestCase):
    """TfL shows a planned Reduced Service only around its trains' times each day."""

    def run_week(self):
        state, sent = {"suffragette": dict(GOOD)}, []
        for day in (15, 16, 17, 18):
            for hhmm, status in (("05:45", suff("Reduced Service", NOTICE)), ("07:05", dict(GOOD))):
                current = {"suffragette": status}
                sent += [(day, m) for m in train_alerts.build_messages(state, current, at(day, hhmm))]
                state = current
        return sent, state

    def test_texted_once_with_its_days(self):
        sent, _ = self.run_week()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 15)
        self.assertTrue(sent[0][1].startswith(
            "Suffragette: Reduced Service. 05:48 and 06:24 trains not running Tue 15 - Fri 18 Dec - Text back"))

    def test_no_morning_text_for_it(self):
        state = {"suffragette": {**suff("Reduced Service", NOTICE), "planned": True,
                                 "alerted": at(15, "05:45").isoformat()}}
        sent = []
        orig = train_alerts.send_all
        train_alerts.send_all = lambda msgs, dry: sent.extend(msgs)
        try:
            train_alerts.send_morning(state, True, at(16, "06:30"))
        finally:
            train_alerts.send_all = orig
        self.assertEqual(sent, [])

    def test_forgotten_after_its_last_day(self):
        _, state = self.run_week()
        current = {"suffragette": suff("Reduced Service", NOTICE.replace("Tuesday 15, Wednesday 16, Thursday 17 and "
                                       "Friday 18 December", "Monday 21 December"))}
        msgs = train_alerts.build_messages(state, current, at(21, "05:45"))
        self.assertEqual(len(msgs), 1)
        self.assertIn("Mon 21 Dec", msgs[0])

    def test_other_disruption_still_texted(self):
        _, state = self.run_week()
        current = {"suffragette": suff("Minor Delays", "Minor delays due to a signal failure.")}
        self.assertEqual(len(train_alerts.build_messages(state, current, at(18, "17:00"))), 1)
        state, current = current, {"suffragette": dict(GOOD)}
        self.assertEqual(train_alerts.build_messages(state, current, at(18, "18:00")),
                         ["Suffragette: back to Good Service."])

    def test_dates(self):
        self.assertEqual(train_alerts.notice_dates(suff("Reduced Service", "15 to 18 December, x."),
                                                   date(2026, 12, 14)),
                         [date(2026, 12, d) for d in (15, 16, 17, 18)])
        self.assertEqual(train_alerts.describe_dates([date(2026, 12, 29), date(2027, 1, 2)]),
                         "Tue 29 Dec - Sat 2 Jan")
