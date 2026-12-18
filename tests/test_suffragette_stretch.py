import os
import sys
import unittest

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
        return train_alerts.short_problem(suff(summary, reason)).split(" - Text back")[0]

    def test_trains_not_running(self):
        self.assertEqual(self.short(
            "Tuesday 15, Wednesday 16, Thursday 17 and Friday 18 December, the 0548 train from Barking Riverside "
            "to Gospel Oak and the 0624 train from Gospel Oak to Barking Riverside will not run."),
            "Suffragette: Reduced Service. 05:48 and 06:24 trains not running")

    def test_train_terminating_early(self):
        self.assertEqual(self.short(
            "Monday 7, Tuesday 8, Wednesday 9, Thursday 10 and Friday 11 December, the 2303 train from Barking "
            "Riverside to Gospel Oak will terminate at Upper Holloway at 2338."),
            "Suffragette: Reduced Service. 23:03 train terminating at Upper Holloway")

    def test_other_reduced_service_is_status_only(self):
        self.assertEqual(self.short("Sunday 15 November, between 1315 and 1445, no service between Woodgrange "
                                    "Park and Barking Riverside."), "Suffragette: Reduced Service")

    def test_other_problems_are_status_only(self):
        self.assertEqual(self.short("No service due to a signal system failure.", "Suspended"),
                         "Suffragette: Suspended")


if __name__ == "__main__":
    unittest.main()
