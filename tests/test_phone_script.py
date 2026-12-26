"""tasker/phone.js, run the way the Tasker tasks run it (tests/phone_sim.js, needs Node)."""
import json
import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import make_tasker  # noqa: E402

SCRIPT = open(os.path.join(ROOT, "tasker", "phone.js")).read()
A, B, W, OUT = "+447700900001", "+447700900002", "+447700900003", "+447700900009"
LABELS = {"trainlist": f"{A},{B},{W},{A}", "admins": A, "women": W, "womenro": ""}
READY = {"TcTopic": "topic1", "TcScript": SCRIPT, "TcScriptAt": "9999999999999"}


@unittest.skipUnless(shutil.which("node"), "needs Node")
class PhoneScriptTests(unittest.TestCase):
    def sim(self, events, globals_=None, serve=SCRIPT):
        case = {"js": {"due": make_tasker.JS_DUE, "keep": make_tasker.JS_KEEP, "run": make_tasker.JS_RUN},
                "rounds": make_tasker.ROUNDS, "labels": LABELS, "globals": dict(READY, **(globals_ or {})),
                "serve": serve, "events": events}
        out = subprocess.run(["node", os.path.join(ROOT, "tests", "phone_sim.js")], input=json.dumps(case),
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def ntfy(self, message, **extra):
        return {"locals": dict({"kind": "ntfy", "message": message, "topic": "topic1"}, **extra)}

    def text(self, body, sender=A, **extra):
        return dict({"locals": {"kind": "sms", "body": body, "from": sender}}, **extra)

    def test_no_percent_in_script(self):
        self.assertNotIn("%", SCRIPT)
        for code in (make_tasker.JS_DUE, make_tasker.JS_KEEP, make_tasker.JS_RUN):
            self.assertNotIn("%", code)
            self.assertNotIn("var ", code)

    def test_alert_handed_to_traincliff_send_once(self):
        msg = "Traincliff Alerts: c2c: Minor Delays."
        out = self.sim([self.ntfy(msg, msgid="m1"), self.ntfy(msg, msgid="m1"), self.ntfy(msg, msgid="m2")])
        self.assertEqual((out["alerts"], out["texts"]), ([msg, msg], []))

    def test_answer_from_sim_2_for_women(self):
        asked = self.sim([self.text("Traincliff", sender=W)])
        rid = asked["posts"][0][1].split()[1]
        out = self.sim([self.ntfy(f"REPLY {rid} Traincliff: Good Service.")], asked["globals"])
        self.assertEqual(out["texts"], [[W, "Traincliff: Good Service.", 2]])

    def test_request_is_posted_and_the_answer_texted_back(self):
        out = self.sim([self.text("Traincliff next")])
        self.assertEqual(len(out["posts"]), 1)
        url, body = out["posts"][0]
        self.assertEqual(url, "https://ntfy.sh/topic1")
        rid, sid, rest = body.split(" ", 3)[1:]
        self.assertEqual(rest, "Traincliff next")
        self.assertNotIn(A, body)
        self.assertEqual(out["texts"], [])
        answer = self.sim([self.ntfy(f"REPLY {rid} Traincliff: 11:22 on time."),
                           self.ntfy(f"REPLY {rid} Traincliff: 11:22 on time.")], out["globals"])
        self.assertEqual(answer["texts"], [[A, "Traincliff: 11:22 on time.", 1]])

    def test_same_sender_keeps_its_code(self):
        first = self.sim([self.text("Traincliff")])
        again = self.sim([self.text("Traincliff more", sender="07700900001")], first["globals"])
        self.assertEqual(first["posts"][0][1].split()[2], again["posts"][0][1].split()[2])

    def test_failed_post_is_retried_3_times_then_not_available(self):
        out = self.sim([self.text("Traincliff", postResults=["none", "500", "none", "none"])])
        self.assertEqual(len(out["posts"]), 4)
        self.assertEqual(len({p[1] for p in out["posts"]}), 1)  # the same request each time
        self.assertEqual(out["waits"], [10, 30, 60])
        self.assertEqual(out["texts"], [[A, make_tasker.UNAVAILABLE, 1]])

    def test_retry_that_works_sends_no_sorry(self):
        out = self.sim([self.text("Traincliff", sender=W, postResults=["none", "200"])])
        self.assertEqual((len(out["posts"]), out["waits"], out["texts"]), (2, [10], []))

    def test_not_in_label_only_noted(self):
        out = self.sim([self.text("Traincliff", sender=OUT)])
        self.assertEqual(out["texts"], [])
        self.assertTrue(out["posts"][0][1].startswith("NOTE "))
        self.assertNotIn(OUT, out["posts"][0][1])

    def test_no_topic_yet(self):
        out = self.sim([self.text("Traincliff")], {"TcTopic": "%TcTopic"})
        self.assertEqual(out["texts"], [[A, "Traincliff is not set up on this phone yet (no ntfy topic).", 1]])

    def test_heartbeat_down_and_back(self):
        down = self.sim([self.ntfy("PING 100"), self.ntfy("CHECK 200"), self.ntfy("CHECK 300")])
        self.assertEqual([t[0] for t in down["texts"]], [A])
        self.assertIn("has stopped", down["texts"][0][1])
        back = self.sim([self.ntfy("PING 400"), self.ntfy("PING 500")], down["globals"])
        self.assertEqual(back["texts"], [[A, "Traincliff: the train checker is running again.", 1]])
        fine = self.sim([self.ntfy("PING 100"), self.ntfy("CHECK 50")])
        self.assertEqual(fine["texts"], [])

    def test_settings_saved(self):
        out = self.sim([self.ntfy('SETTINGS {"keyword": "textcliff"}')])
        self.assertEqual(out["globals"]["TcSettings"], '{"keyword": "textcliff"}')

    def test_script_fetched_when_due_and_kept_if_bad(self):
        out = self.sim([self.ntfy("PING 1")], {"TcScript": "%TcScript", "TcScriptAt": "%TcScriptAt"})
        self.assertEqual((out["fetched"], out["errors"]), (1, []))
        self.assertEqual(out["globals"]["TcScript"], SCRIPT)
        broken = "// " + make_tasker.SCRIPT_MARK + "\n(function ( {"
        kept = self.sim([self.ntfy("PING 1")], {"TcScriptAt": "0"}, serve=broken)
        self.assertEqual((kept["fetched"], kept["globals"]["TcScript"]), (1, SCRIPT))
        fresh = self.sim([self.ntfy("PING 1")])
        self.assertEqual(fresh["fetched"], 0)

    def test_no_script_at_all_reports_an_error(self):
        out = self.sim([self.text("Traincliff")], {"TcScript": "%TcScript", "TcScriptAt": "%TcScriptAt"},
                       serve=None)
        self.assertEqual(out["errors"], ["no script yet"])
        self.assertEqual((out["texts"], out["posts"]), ([], []))  # Tasker's own fallback answers


if __name__ == "__main__":
    unittest.main()
