import io
import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import textback
import train_alerts
from textback import UK, parse

NOW = datetime(2026, 12, 14, 21, 20, tzinfo=UK)  # a Monday


def leg(frm, to, dep, arr, mode="national-rail"):
    return {"departurePoint": {"commonName": f"{textback.STATIONS[frm][1]} Rail Station",
                               "naptanId": textback.STATIONS[frm][0], "platformName": ""},
            "arrivalPoint": {"commonName": f"{textback.STATIONS[to][1]} Rail Station",
                             "naptanId": textback.STATIONS[to][0], "platformName": ""},
            "departureTime": f"2026-12-14T{dep}:00", "arrivalTime": f"2026-12-14T{arr}:00",
            "mode": {"id": mode}, "isDisrupted": mode == "overground"}


# Shape of TfL's Journey Planner answer for Westcliff to South Tottenham.
JOURNEYS = {"journeys": [
    {"startDateTime": "2026-12-14T21:22:00", "arrivalDateTime": "2026-12-14T22:28:00", "duration": 66,
     "legs": [leg("WCF", "BKG", "21:22", "21:57"), leg("BKG", "STO", "22:09", "22:28", "overground")]},
    {"startDateTime": "2026-12-14T21:38:00", "arrivalDateTime": "2026-12-14T22:48:00", "duration": 70,
     "legs": [leg("WCF", "BKG", "21:38", "22:16"), leg("BKG", "STO", "22:29", "22:48", "overground")]},
]}


def journey(start, stops):
    c2c = leg("WCF", "BKG", start, "23:00")
    c2c["path"] = {"stopPoints": [{"name": f"{s} Rail Station"} for s in stops]}
    return {"startDateTime": f"2026-12-14T{start}:00", "arrivalDateTime": f"2026-12-14T{start}:59:00"[:19],
            "duration": 70, "legs": [c2c]}


BASILDON = ["Pitsea", "Basildon", "Upminster", "Barking"]
OCKENDON = ["Pitsea", "Grays", "Ockendon", "Upminster", "Barking"]


class BasildonFirstTests(unittest.TestCase):
    def test_long_trains_left_out_and_next_page_fetched(self):
        pages = [{"journeys": [journey("21:00", BASILDON), journey("21:10", OCKENDON)]},
                 {"journeys": [journey("21:30", BASILDON), journey("21:40", BASILDON)]}]
        asked = []
        found = textback.find_journeys("WCF", "STO", NOW, lambda f, t, w: asked.append(w) or pages[len(asked) - 1], 3)
        self.assertEqual([j["startDateTime"][11:16] for j in found], ["21:00", "21:30", "21:40"])
        self.assertEqual(asked[1], datetime(2026, 12, 14, 21, 11, tzinfo=textback.UK))

    def change(self, start, arrive):
        j = journey(start, BASILDON)
        j["arrivalDateTime"] = f"2026-12-14T{arrive}:00"
        j["legs"] = [leg("WCF", "BKG", start, "08:00"), leg("WCF", "BKG", "08:05", arrive)]
        return j

    def direct(self, start, arrive):
        j = journey(start, BASILDON)
        j["arrivalDateTime"] = f"2026-12-14T{arrive}:00"
        return j

    def test_quicker_change_kept_slower_one_dropped(self):
        data = {"journeys": [self.change("07:38", "08:21"), self.change("07:40", "08:50"),
                             self.direct("08:11", "08:45"), self.direct("08:28", "09:06")]}
        found = textback.find_journeys("WCF", "BKG", NOW, lambda f, t, w: data, 3)
        # 07:40 with a change gets there after the 08:11 direct: left out.
        self.assertEqual([j["startDateTime"][11:16] for j in found], ["07:38", "08:11", "08:28"])

    def test_direct_wins_a_tie(self):
        data = {"journeys": [self.change("08:11", "08:45"), self.direct("08:11", "08:45")]}
        found = textback.find_journeys("WCF", "BKG", NOW, lambda f, t, w: data, 3)
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0]["legs"]), 1)

    def test_bus_or_change_when_no_direct_train(self):
        bus = journey("06:13", [])
        bus["legs"] = [leg("WCF", "BKG", "06:13", "06:40"), leg("WCF", "BKG", "06:45", "07:30", "replacement-bus")]
        found = textback.find_journeys("WCF", "BKG", NOW, lambda f, t, w: {"journeys": [bus]})
        self.assertEqual(len(found), 1)
        self.assertIn("\n06:45 BUS > BKG 07:30", textback.describe_journey(found[0]))

    def test_long_train_beats_bus(self):
        bus = journey("06:13", [])
        bus["legs"] = [leg("WCF", "BKG", "06:13", "07:30", "replacement-bus")]
        data = {"journeys": [bus, journey("06:30", OCKENDON)]}
        found = textback.find_journeys("WCF", "BKG", NOW, lambda f, t, w: data)
        self.assertEqual([j["startDateTime"][11:16] for j in found], ["06:30"])

    def test_long_trains_when_nothing_goes_via_basildon(self):
        data = {"journeys": [journey("21:10", OCKENDON)]}
        found = textback.find_journeys("WCF", "STO", NOW, lambda f, t, w: data)
        self.assertEqual(len(found), 1)
        self.assertIn("21:10-21:10 (1h 10m)\n21:10 via Ockendon > BKG", textback.describe_journey(found[0]))


def single(frm, to, dep, arr, mode="national-rail", stops=None):
    l = leg(frm, to, dep, arr, mode)
    if stops:
        l["path"] = {"stopPoints": [{"name": f"{s} Rail Station"} for s in stops]}
    return {"startDateTime": f"2026-12-14T{dep}:00", "arrivalDateTime": f"2026-12-14T{arr}:00",
            "duration": 0, "legs": [l]}


C2C = [("21:22", "21:57"), ("21:38", "22:16"), ("21:52", "22:27"), ("22:08", "22:46"), ("22:22", "22:57")]
SUFF = ["21:58", "22:09", "22:29", "22:49", "23:09"]


def fake_tfl(frm, to, when):
    """TfL's planner for a single train: every train leaving at or after `when`."""
    hm = when.strftime("%H:%M")
    if (frm, to) == ("WCF", "BKG"):
        rows = [single("WCF", "BKG", d, a, stops=BASILDON) for d, a in C2C if d >= hm]
    else:
        rows = [single("BKG", "STO", d, f"{int(d[:2]) + (int(d[3:]) + 19) // 60:02d}:{(int(d[3:]) + 19) % 60:02d}",
                       "overground") for d in SUFF if d >= hm]
    return {"journeys": rows[:3]}


class PlanTests(unittest.TestCase):
    def test_one_minute_change_also_gives_a_safer_train(self):
        # 21:22 makes the 21:58 with 1 minute; nothing earlier makes it, so no extra.
        plans = textback.plan_journeys("WCF", "STO", NOW, fake_tfl, 1)
        self.assertEqual([p["startDateTime"][11:16] for p in plans], ["21:22"])

        def tfl(frm, to, when):  # two c2c trains catch the 22:09: the 21:38 (13 min), the 21:52 (1 min)
            if (frm, to) == ("WCF", "BKG"):
                rows = [single("WCF", "BKG", d, a, stops=BASILDON)
                        for d, a in (("21:38", "21:56"), ("21:52", "22:08")) if d >= when.strftime("%H:%M")]
                return {"journeys": rows}
            return {"journeys": [single("BKG", "STO", d, a, "overground")
                                 for d, a in (("22:09", "22:28"), ("22:29", "22:48")) if d >= when.strftime("%H:%M")][:1]}
        plans = textback.plan_journeys("WCF", "STO", NOW, tfl, 1)
        self.assertEqual([(p["startDateTime"][11:16], p["change"]) for p in plans], [("21:38", 13), ("21:52", 1)])

    def test_one_minute_change_is_planned_and_marked(self):
        plans = textback.plan_journeys("WCF", "STO", NOW, fake_tfl, 3)
        # 21:22 gets to Barking 21:57 and makes the 21:58: a 1 minute change.
        self.assertEqual([(p["startDateTime"][11:16], p["change"]) for p in plans],
                         [("21:22", 1), ("21:52", 2), ("22:08", 3)])
        self.assertIn("BKG 21:57\n21:58 (1m)", textback.describe_journey(plans[0]))
        # The 21:38 also makes the 22:29 but leaves earlier, so it's left out.
        self.assertIn("BKG 22:27\n22:29 (2m)", textback.describe_journey(plans[1]))
        self.assertEqual(plans[0]["duration"], 55)
        self.assertIn("(55m)", textback.describe_journey(plans[0]))

    def test_same_connection_keeps_the_later_train(self):
        # Only one Suffragette after 22:00: both c2c trains make it, keep the later one.
        def tfl(frm, to, when):
            if (frm, to) == ("WCF", "BKG"):
                return fake_tfl(frm, to, when)
            return {"journeys": [single("BKG", "STO", "22:30", "22:49", "overground")]
                    if when.strftime("%H:%M") <= "22:30" else []}
        plans = textback.plan_journeys("WCF", "STO", NOW, tfl, count=1)
        self.assertEqual(plans[0]["startDateTime"][11:16], "21:52")
        self.assertEqual(plans[0]["change"], 3)

    def test_barking_journeys_are_not_joined(self):
        plans = textback.plan_journeys("WCF", "BKG", NOW, fake_tfl, 3)
        self.assertEqual([p["startDateTime"][11:16] for p in plans], ["21:22", "21:38", "21:52"])


class ParseTests(unittest.TestCase):
    def test_status(self):
        for text in ("Traincliff", "traincliff status", "TRAINCLIFF Status.", " Traincliff: now"):
            self.assertEqual(parse(text, NOW), ("status",), text)

    def test_help(self):
        self.assertEqual(parse("Traincliff help", NOW), ("help",))

    def test_journey_now(self):
        self.assertEqual(parse("Traincliff WCF to STO", NOW), ("journey", [("WCF", "STO")], NOW))
        self.assertEqual(parse("traincliff south tottenham westcliff", NOW), ("journey", [("STO", "WCF")], NOW))

    def test_journey_later(self):
        at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=UK)
        self.assertEqual(parse("Traincliff STO to WCF 18:30", NOW)[2], at(15, 18, 30))  # passed: tomorrow
        self.assertEqual(parse("Traincliff WCF to STO tomorrow 8:15", NOW)[2], at(15, 8, 15))
        self.assertEqual(parse("Traincliff WCF to STO sun 10:00", NOW)[2], at(20, 10, 0))
        self.assertEqual(parse("Traincliff WCF to STO 21/12 0745", NOW)[2], at(21, 7, 45))
        self.assertEqual(parse("Traincliff WCF to STO at 6pm", NOW)[2], at(15, 18, 0))
        self.assertEqual(parse("Traincliff WCF to STO wednesday", NOW)[2], at(16, 6, 0))

    def test_loose_requests(self):
        at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=UK)
        both = [("WCF", "STO"), ("STO", "WCF")]  # mornings
        back = [("STO", "WCF"), ("WCF", "STO")]  # from 14:00
        cases = {
            "Traincliff next wcf": ([("WCF", "STO")], NOW),
            "Traincliff next stop": ([("STO", "WCF")], NOW),
            "Traincliff next": (back, NOW),
            "Traincliff 2 pm": (back, at(15, 14, 0)),  # 2pm has passed: tomorrow
            "Traincliff 14:00 tomorrow": (back, at(15, 14, 0)),
            "Traincliff to STO": ([("WCF", "STO")], NOW),
            "Traincliff to wcf from sto": ([("STO", "WCF")], NOW),
            "Traincliff barking": ([("BKG", "WCF"), ("BKG", "STO")], NOW),
            "Traincliff WCF -> STO": ([("WCF", "STO")], NOW),
            "Traincliff what's the next train home from tottenham please": ([("STO", "WCF")], NOW),
            "Traincliff first train sunday": (both, at(20, 4, 0)),
            "Traincliff in the morning": (both, at(15, 6, 0)),
            "Traincliff tomorrow 13:30": (both, at(15, 13, 30)),
            "Traincliff tonight": (back, NOW),
            "Traincliff in 30 min": (back, at(14, 21, 50)),
            "Traincliff westcliff 8am tomorrow": ([("WCF", "STO")], at(15, 8, 0)),
            "Traincliff 21/12 8.15 wcf sto": ([("WCF", "STO")], at(21, 8, 15)),
        }
        for text, (pairs, when) in cases.items():
            self.assertEqual(parse(text, NOW), ("journey", pairs, when), text)

    def test_autocorrected_keyword(self):
        for text in ("Train lift 7:30 wcf", "Train cliff 7:30 wcf", "trainclif 7:30 wcf", "Traincliffe 7:30 wcf",
                     "Train-cliff 7:30 wcf"):
            self.assertEqual(parse(text, NOW)[1], [("WCF", "STO")], text)

    def test_next_week(self):
        at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=UK)  # NOW is Monday 14th
        self.assertEqual(parse("Traincliff next week Tuesday", NOW)[2], at(22, 6, 0))
        self.assertEqual(parse("Traincliff next tuesday", NOW)[2], at(22, 6, 0))
        self.assertEqual(parse("Traincliff sto next week", NOW)[1:], ([("STO", "WCF")], at(21, 6, 0)))
        self.assertEqual(parse("Traincliff next week sunday 10am", NOW)[2], at(27, 10, 0))
        self.assertEqual(parse("Traincliff tuesday", NOW)[2], at(15, 6, 0))

    def test_not_understood(self):
        for text in ("Traincliff WCF to WCF", "Traincliff WCF to STO next year",
                     "Traincliff hello", "Traincliff WCF to STO 25:00"):
            self.assertEqual(parse(text, NOW), ("unknown",), text)


class JourneyTests(unittest.TestCase):
    def test_reply_with_live_platforms(self):
        board = {"trainServices": [
            {"std": "2026-12-14T21:22:00", "etd": "2026-12-14T21:25:00", "platform": "2"},
            {"std": "2026-12-14T21:38:00", "etd": "2026-12-14T21:38:00", "platform": "1"},
            {"std": "2026-12-14T22:09:00", "etd": "2026-12-14T22:09:00", "platform": "7"},
            {"std": "2026-12-14T22:29:00", "isCancelled": True, "platform": "7"},
        ]}
        live = textback.live_legs(JOURNEYS["journeys"], NOW, lambda frm, to, when: board)
        self.assertEqual(textback.journey_reply("WCF", "STO", NOW, JOURNEYS, live, now=NOW),
                         "WCF>STO:\n"
                         "1) 21:22-22:28 (1h 06m)\n21:22 Plat.2 +3m > BKG 21:57\n22:09 Plat.7 OT > STO 22:28\n\n"
                         "2) 21:38-22:48 (1h 10m)\n21:38 Plat.1 OT > BKG 22:16\n22:29 Plat.7 CANC > STO 22:48")

    def test_reply_without_boards(self):
        def broken(frm, to, when):
            raise OSError("down")
        live = textback.live_legs(JOURNEYS["journeys"], NOW, broken)
        self.assertEqual(live, {})
        self.assertTrue(textback.journey_reply("WCF", "STO", NOW, JOURNEYS, live, now=NOW).startswith(
            "WCF>STO:\n1) 21:22-22:28 (1h 06m)\n21:22 > BKG 21:57\n22:09 > STO 22:28\n"))

    def test_tomorrow_gets_platform_but_no_running(self):
        board = {"trainServices": [{"std": "2026-12-14T21:22:00", "etd": "2026-12-14T21:30:00", "platform": "2"}]}
        asked = []
        live = textback.live_legs(JOURNEYS["journeys"][:1], NOW - timedelta(hours=10),
                                  lambda f, t, when: asked.append(when) or board)
        self.assertEqual(live[("WCF", "21:22")], {"platform": "2", "status": ""})
        self.assertEqual(asked[0], datetime(2026, 12, 14, 21, 17, tzinfo=UK))

    def test_platform_at_a_change_on_the_way(self):
        j = {"startDateTime": "2026-12-14T21:38:00", "arrivalDateTime": "2026-12-14T22:21:00", "duration": 43,
             "legs": [leg("WCF", "BKG", "21:38", "22:07"), leg("WCF", "BKG", "22:13", "22:21")]}
        j["legs"][0]["arrivalPoint"] = {"commonName": "Upminster Rail Station", "naptanId": "910GUPMNSTR"}
        j["legs"][1]["departurePoint"] = {"commonName": "Upminster Rail Station", "naptanId": "910GUPMNSTR"}
        boards = {("WCF", "UPM"): [{"std": "2026-12-14T21:38:00", "platform": "1"}],
                  ("UPM", "BKG"): [{"std": "2026-12-14T22:13:00", "platform": "4"}]}
        live = textback.live_legs([j], NOW, lambda f, t, w: {"trainServices": boards[(f, t)]})
        self.assertEqual(textback.describe_journey(j, live),
                         "21:38-22:21 (43m)\n21:38 Plat.1 OT > Upminster 22:07\n22:13 Plat.4 OT > BKG 22:21")

    def test_trains_more_than_a_day_away_are_not_looked_up(self):
        calls = []
        textback.live_legs(JOURNEYS["journeys"], NOW - timedelta(hours=31), lambda f, t, w: calls.append(f))
        self.assertEqual(calls, [])

    def test_no_journeys(self):
        self.assertEqual(textback.journey_reply("WCF", "STO", NOW, {"journeys": []}, now=NOW),
                         "WCF>STO: no trains found.")
        self.assertEqual(textback.journey_reply("WCF", "STO", NOW + timedelta(days=1), {"journeys": []}, now=NOW),
                         "WCF>STO Tue: no trains found.")


class PlannerNotFoundTests(unittest.TestCase):
    def test_404_is_no_trains_found_not_sorry(self):
        # 24 Dec 23:21: TfL's planner answered 404 for STO late at night.
        import io
        import urllib.error
        def not_found(*args, **kwargs):
            raise urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b""))
        good = {"name": "x", "ok": True, "summary": "Good Service", "reasons": []}
        with mock.patch("urllib.request.urlopen", not_found):
            reply = train_alerts.reply_to("traincliff sto", {"c2c": good, "suffragette": dict(good)},
                                          datetime(2026, 12, 24, 23, 21, tzinfo=UK), {}, "u1")
        self.assertEqual(reply, "STO>WCF: no trains found.")

    def test_other_errors_still_raise(self):
        import io
        import urllib.error
        def server_error(*args, **kwargs):
            raise urllib.error.HTTPError("u", 500, "Error", {}, io.BytesIO(b""))
        with mock.patch("urllib.request.urlopen", server_error):
            with self.assertRaises(urllib.error.HTTPError):
                textback.fetch_journeys("STO", "BKG", datetime(2026, 12, 24, 23, 21, tzinfo=UK))


class RequestTests(unittest.TestCase):
    def message(self, text, minutes_ago=0, id="m1"):
        return {"event": "message", "id": id, "message": text,
                "time": int((NOW - timedelta(minutes=minutes_ago)).timestamp())}

    def test_only_recent_ask_messages(self):
        messages = [self.message("Traincliff Alerts: c2c: Good Service."), self.message("ASK 17 Traincliff"),
                    self.message("REPLY 17 Traincliff: ..."), self.message("ASK 12 Traincliff", minutes_ago=30)]
        self.assertEqual(textback.requests_in(messages, NOW), [("17", None, "Traincliff")])

    def test_sender_code(self):
        messages = [self.message("ASK 17 u1734 Traincliff next")]
        self.assertEqual(textback.requests_in(messages, NOW), [("17", "u1734", "Traincliff next")])

    def test_answer_requests_replies_and_moves_on(self):
        state = {}
        sent = []
        messages = [self.message("ASK 17 Traincliff help", id="a"), self.message("REPLY 17 x", id="b")]
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(textback, "poll", return_value=messages) as poll, \
             mock.patch.object(train_alerts, "send_ntfy", side_effect=lambda body, *a: sent.append(body)):
            train_alerts.answer_requests(state, ["c2c"], dry_run=False, now=NOW)
        self.assertEqual(poll.call_args[0][1], "10m")
        self.assertEqual(state["_ask_since"], str(int(NOW.timestamp()) - 1))
        self.assertEqual(sent, ["REPLY 17 Traincliff: " + textback.HELP])

    def test_resent_request_answered_once(self):
        state = {}
        sent = []
        first = [self.message("ASK 17 u1 Traincliff help", id="a")]
        again = [self.message("ASK 17 u1 Traincliff help", id="b"), self.message("ASK 18 u1 Traincliff help", id="c")]
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(textback, "poll", side_effect=[first, again]), \
             mock.patch.object(train_alerts, "send_ntfy", side_effect=lambda body, *a: sent.append(body)):
            train_alerts.answer_requests(state, ["c2c"], dry_run=False, now=NOW)
            train_alerts.answer_requests(state, ["c2c"], dry_run=False, now=NOW)
        self.assertEqual([b.split()[1] for b in sent], ["17", "18"])

    def test_delayed_check_does_not_bring_back_old_messages(self):
        # 23 Dec: a CHECK booked at 07:31 was delivered at 08:21. ntfy files it under 07:31, so
        # reading "since" its id gave everything from 07:31 again, every 20 seconds.
        state = {}
        old = self.message("ASK 17 u1 Traincliff help", minutes_ago=22, id="a")
        check = self.message("CHECK 1", id="chk")
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(textback, "poll", side_effect=[[old, check], [old, check], []]) as poll, \
             mock.patch.object(train_alerts, "send_ntfy"), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            for _ in range(3):
                train_alerts.answer_requests(state, ["c2c"], dry_run=False, now=NOW)
        since = [c[0][1] for c in poll.call_args_list]
        self.assertEqual(since[1:], [str(int(NOW.timestamp()) - 1)] * 2)  # by time, not by the CHECK's id
        self.assertEqual(out.getvalue().count("Skipping old request"), 1)  # not again on the next read

    def test_nothing_answered_over_shabbat(self):
        state = {}
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(textback, "poll", return_value=[self.message("ASK 17 Traincliff", id="a")]), \
             mock.patch.object(train_alerts, "send_ntfy") as send:
            train_alerts.answer_requests(state, ["c2c"], dry_run=False, now=NOW, answer=False)
        send.assert_not_called()
        self.assertEqual(state["_ask_since"], str(int(NOW.timestamp()) - 1))

    def test_failed_lookup_says_sorry(self):
        sent = []
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(textback, "poll", return_value=[self.message("ASK 5 Traincliff WCF to STO")]), \
             mock.patch.object(textback, "fetch_journeys", side_effect=OSError("down")), \
             mock.patch.object(train_alerts, "send_ntfy", side_effect=lambda body, *a: sent.append(body)):
            train_alerts.answer_requests({}, ["c2c"], dry_run=False, now=NOW)
        self.assertTrue(sent[0].startswith("REPLY 5 Traincliff: Sorry, the train information couldn't be read"))


class FollowUpTests(unittest.TestCase):
    def ask(self, text, memory, sender="u1", minutes=0):
        with mock.patch.dict(os.environ, {"NR_LDB_KEY": ""}), \
             mock.patch.object(textback, "fetch_journeys", side_effect=lambda f, t, w, k: fake_tfl(f, t, w)):
            return train_alerts.reply_to(text, ["c2c"], NOW + timedelta(minutes=minutes), memory, sender)

    def starts(self, reply):
        return re.findall(r"(\d\d:\d\d)-\d\d:\d\d \(", reply)

    def test_same_again_gives_later_journeys(self):
        memory = {}
        self.assertEqual(self.starts(self.ask("Traincliff WCF to STO", memory)), ["21:22", "21:52"])
        self.assertEqual(self.starts(self.ask("Traincliff WCF to STO", memory, minutes=2)), ["22:08", "22:22"])

    def test_next_is_one_train(self):
        memory = {}
        self.assertEqual(self.starts(self.ask("Traincliff next wcf", memory)), ["21:22"])
        self.assertEqual(self.starts(self.ask("Traincliff next wcf", memory, minutes=1)), ["21:52"])
        self.assertEqual(self.starts(self.ask("Traincliff more", memory, minutes=2)), ["22:08"])

    def test_next_week_is_not_just_one_train(self):
        with mock.patch.dict(os.environ, {"NR_LDB_KEY": ""}), \
             mock.patch.object(textback, "fetch_journeys", side_effect=lambda f, t, w, k: fake_tfl(f, t, w)):
            reply = train_alerts.reply_to("Traincliff wcf next tuesday", ["c2c"], NOW, {}, "u1")
        self.assertIn("2) ", reply)

    def test_earlier(self):
        memory = {}
        self.assertEqual(self.starts(self.ask("Traincliff wcf 22:20", memory)), ["22:22"])
        # 22:22 is the last on the fake timetable after 22:20; before it come 21:52 and 22:08.
        self.assertEqual(self.starts(self.ask("Traincliff earlier", memory, minutes=1)), ["21:52", "22:08"])
        self.assertEqual(self.starts(self.ask("Traincliff earlier", memory, minutes=2)), ["21:22"])
        self.assertEqual(self.starts(self.ask("Traincliff more", memory, minutes=3)), ["21:52", "22:08"])

    def test_earlier_keeps_next_as_one_train(self):
        memory = {}
        self.ask("Traincliff next wcf", memory, minutes=40)  # 22:00: the 22:08
        self.assertEqual(self.starts(self.ask("Traincliff earlier", memory, minutes=41)), ["21:52"])

    def test_earlier_with_nothing_before(self):
        reply = self.ask("Traincliff earlier", {})
        self.assertTrue(reply.startswith("Text Traincliff with a journey first"))

    def test_more(self):
        memory = {}
        self.ask("Traincliff wcf sto", memory)
        self.assertEqual(self.starts(self.ask("Traincliff more", memory, minutes=1)), ["22:08", "22:22"])

    def test_someone_else_or_much_later_starts_again(self):
        memory = {}
        self.ask("Traincliff WCF to STO", memory)
        self.assertEqual(self.starts(self.ask("Traincliff WCF to STO", memory, sender="u2"))[0], "21:22")
        self.assertEqual(self.starts(self.ask("Traincliff WCF to STO", memory, minutes=30))[0], "21:52")  # 21:22 has left

    def test_after_midnight_gets_the_day(self):
        late = {"journeys": [{"startDateTime": "2026-12-14T23:50:00", "arrivalDateTime": "2026-12-15T00:50:00",
                              "duration": 60, "legs": []},
                             {"startDateTime": "2026-12-15T04:26:00", "arrivalDateTime": "2026-12-15T05:59:00",
                              "duration": 93, "legs": []}]}
        reply = textback.journey_reply("WCF", "STO", NOW, late, now=NOW)
        self.assertTrue(reply.startswith("WCF>STO:\n1) 23:50-00:50 (1h 00m)"), reply)
        self.assertIn("2) Tue 04:26-05:59 (1h 33m)", reply)
        self.assertTrue(textback.journey_reply("WCF", "STO", NOW, {"journeys": late["journeys"][1:]}, now=NOW)
                        .startswith("WCF>STO Tue:\n04:26-05:59"))

    def test_quick_change_and_far_dates(self):
        plans = textback.plan_journeys("WCF", "STO", NOW, fake_tfl)
        self.assertIn("BKG 21:57\n21:58 (1m) > STO", textback.describe_journey(plans[0]))
        self.assertEqual(textback._day(NOW + timedelta(days=8), NOW), "Tue 22/12")


class SettingsTests(unittest.TestCase):
    def test_sent_when_changed_and_daily(self):
        state, sent = {}, []
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), \
             mock.patch.object(train_alerts, "send_ntfy", side_effect=lambda body, *a: sent.append(body)):
            train_alerts.push_settings(state, False, NOW)
            train_alerts.push_settings(state, False, NOW + timedelta(hours=1))
            train_alerts.push_settings(state, False, NOW + timedelta(hours=25))
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[0].startswith("SETTINGS {"))
        settings = json.loads(sent[0][len("SETTINGS "):])
        self.assertEqual(settings["keyword"], "textcliff")
        self.assertIn("{name}", settings["footer"])


if __name__ == "__main__":
    unittest.main()


class RequestLogTests(unittest.TestCase):
    def test_log_line_has_no_number_or_sender_code(self):
        import io
        from contextlib import redirect_stdout
        import train_alerts
        out = io.StringIO()
        with redirect_stdout(out):
            train_alerts.log_request("u1734000111222", "Traincliff call 07838123456", "Sorry, I didn't understand that.")
        line = out.getvalue()
        self.assertIn("not understood", line)
        self.assertNotIn("07838123456", line)
        self.assertNotIn("u1734000111222", line)
