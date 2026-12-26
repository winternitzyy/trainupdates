"""Build tasker/Textcliff.prj.xml, the Tasker project for Textcliff and Traincliff.

Run: python scripts/make_tasker.py

Tasks kept as they were in the file: Label numbers, Traincliff send, Test lookup,
Test send, Debug lookup. Men / Women Textcliff come from tasker/textcliff_original.xml
(as they were before the text-back) with a "stop on Traincliff" step added, unless
USE_SETTINGS is switched on. Built here: Traincliff alert, Traincliff text-back, and the
Traincliff text-back profile.

Settings (keyword, bounce message, footer) come from tasker/settings.json, which the
checker sends to the phone as "SETTINGS {...}"; the phone keeps the last copy in
%TcSettings, and the defaults below are used until the first copy arrives.
"""

import copy
import os
import xml.etree.ElementTree as ET

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PROJECT = os.path.join(ROOT, "tasker", "Textcliff.prj.xml")
TRAINCLIFF_ONLY = os.path.join(ROOT, "tasker", "Traincliff.prj.xml")
STAMP = "1760800000000"

DEFAULT_KEYWORD = "textcliff"
DEFAULT_BOUNCE = "Your message was not sent. Please include the word Textcliff in your message."
DEFAULT_FOOTER = "Sent by {name} {number}\n{time} {date}"
MEN_SIM, WOMEN_SIM = "3 - Sim 1", "3 - Sim 2"
# Also what phones autocorrect it to: Train cliff, Train lift, Trainclif (as in textback.KEYWORD).
TRAINCLIFF = r"(?i)^\s*train[\s-]*(cliffe?|clif|lift)\b"
PHONE = r"^\+\d{10,}$"

# Textcliff (Men / Women) reading the keyword, bounce and footer from the settings sent by
# the checker. Off for now: Textcliff keeps its original tasks until this is switched on.
USE_SETTINGS = False

# Condition operators
MATCH, NOT_MATCH, REGEX, NOT_REGEX = 2, 3, 4, 5


def el(tag, text=None, **attrs):
    e = ET.Element(tag, {k.rstrip("_"): str(v) for k, v in attrs.items()})
    if text is not None:
        e.text = text
    return e


def sub(parent, tag, text=None, **attrs):
    e = el(tag, text, **attrs)
    parent.append(e)
    return e


def s(n, value=""):
    e = el("Str", sr=f"arg{n}", ve="3")
    if value:
        e.text = value
    return e


def i(n, value=0):
    return el("Int", sr=f"arg{n}", val=value)


def conditions(*conds, any_=False):
    """[(lhs, op, rhs)] -> ConditionList (all must hold, or any if any_)."""
    cl = el("ConditionList", sr="if")
    for n in range(len(conds) - 1):
        sub(cl, f"bool{n}", "Or" if any_ else "And")
    for n, (lhs, op, rhs) in enumerate(conds):
        c = sub(cl, "Condition", sr=f"c{n}", ve="3")
        sub(c, "lhs", lhs)
        sub(c, "op", str(op))
        sub(c, "rhs", rhs)
    return cl


def action(code, args, cond=None, keep_going=False):
    a = el("Action", ve="7")
    sub(a, "code", str(code))
    if keep_going:
        sub(a, "se", "false")
    if cond is not None and (not isinstance(cond, list) or cond):
        a.append(conditions(*cond) if isinstance(cond, list) else cond)
    for arg in args:
        a.append(arg)
    return a


# ------------------------------------------------------------------ actions

def set_var(name, value, cond=None, recurse=False, append=False, any_=False, maths=False):
    if cond and any_:
        cond = conditions(*cond, any_=True)
    return action(547, [s(0, name), s(1, value), i(2, int(recurse)), i(3, int(maths)), i(4, int(append)), i(5, 3),
                        i(6)], cond)


def replace(name, pattern, with_, cond=None):
    """Variable Search Replace: replace every match of `pattern` in `name` with `with_`."""
    return action(598, [s(0, name), s(1, pattern), i(2), i(3), i(4), s(5), i(6, 1), s(7, with_)], cond)


def find(name, pattern, store, cond=None):
    """Variable Search Replace: store the matches of `pattern` in `name` as the array `store`."""
    return action(598, [s(0, name), s(1, pattern), i(2), i(3), i(4), s(5, store), i(6), s(7)], cond,
                  keep_going=True)


def perform(task, par1, result, cond=None):
    a = action(130, [], cond)
    a.append(s(0, task))
    pri = sub(a, "Int", sr="arg1")
    sub(pri, "var", "%priority")
    for arg in (s(2, par1), s(3), s(4, result), i(5), i(6), s(7), i(8)):
        a.append(arg)
    return a


def stop(cond=None):
    """Return with no value: ends the task."""
    return action(126, [s(0), i(1, 1), i(2), s(3), i(4)], cond)


def sms(to, body, sim, cond=None):
    return action(41, [s(0, to), s(1, body), i(2), s(3, sim)], cond)


def split(name):
    return action(590, [s(0, name), s(1, ","), i(2)])


def dedupe(name):
    return action(369, [s(0, name), i(1)])


def for_each(var, items):
    return action(39, [s(0, var), s(1, items), i(2)])


def if_(cond):
    return action(37, [], cond)


END_FOR = lambda: action(40, [])
END_IF = lambda: action(38, [])


def http_post(url, body, cond=None):
    """HTTP Request: POST `body` to `url` (30 s timeout); carries on if it fails."""
    return action(339, [i(1, 1), s(2, url), s(3), s(4), s(5, body), s(6), s(7),
                        i(8, 30), i(9), i(10), i(11), i(12)], cond, keep_going=True)


def http_get(url):
    """HTTP Request: GET `url` into %http_data (10 s timeout); carries on if it fails."""
    return action(339, [i(1, 0), s(2, url), s(3), s(4), s(5), s(6), s(7),
                        i(8, 10), i(9), i(10), i(11), i(12)], keep_going=True)


def wait_var(var, cond=None):
    """Wait: pause the task for the number of seconds in `var`."""
    secs = el("Int", sr="arg1")
    sub(secs, "var", var)
    return action(30, [i(0), secs, i(2), i(3), i(4)], cond)


def javascriptlet(code):
    """JavaScriptlet: run `code` (auto exit, 45 s timeout); carries on if it fails."""
    return action(129, [s(0, code), s(1), i(2, 1), i(3, 45)], keep_going=True)


def sender():
    """%from: the sender's number in +44 form."""
    return [set_var("%from", "%SMSRF"), replace("%from", "^0", "+44")]


def settings():
    """%keyword, %bounce and %footer from the settings the checker sent, else the defaults
    (also if a setting can't be read, which leaves "%TcSettings..." or "{..." in the variable)."""
    acts = [set_var("%keyword", "%TcSettings.keyword"),
            set_var("%keyword", DEFAULT_KEYWORD, [("%keyword", NOT_REGEX, "^[A-Za-z0-9 ]+$")]),
            set_var("%bounce", "%TcSettings.bounce"),
            set_var("%bounce", DEFAULT_BOUNCE, [("%bounce", REGEX, "^[%{]")]),
            set_var("%footer", "%TcSettings.footer"),
            set_var("%footer", DEFAULT_FOOTER, [("%footer", REGEX, "^[%{]")])]
    for token, value in (("name", "%SMSRN"), ("number", "%SMSRF"), ("time", "%SMSRT"), ("date", "%SMSRD")):
        acts.append(replace("%footer", r"\{" + token + r"\}", value))
    return acts


def forward(lists, sim):
    """Send the received text, with the footer, to everyone in `lists`."""
    return [set_var("%sendto", lists), split("%sendto"), dedupe("%sendto"),
            for_each("%num", "%sendto()"),
            sms("%num", "%SMSRB\n%footer", sim, [("%num", REGEX, PHONE)]),
            END_FOR()]


# ------------------------------------------------------------------ tasks

def men_task():
    return [
        stop([("%SMSRB", REGEX, TRAINCLIFF)]),  # a Traincliff request, not a Textcliff message
        *settings(), *sender(),
        perform("Label numbers", "Men Textcliff", "%men"),
        perform("Label numbers", "Men Textcliff Receive Only", "%menro"),
        perform("Label numbers", "Women Textcliff", "%women"),
        if_([("%men", MATCH, "*%from*"), ("%SMSRB", REGEX, "(?i)%keyword")]),
        *forward("%men,%menro", MEN_SIM),
        END_IF(),
        sms("%SMSRF", "%bounce", MEN_SIM,
            [("%men", MATCH, "*%from*"), ("%SMSRB", NOT_REGEX, "(?i)%keyword"), ("%women", NOT_MATCH, "*%from*")]),
    ]


def women_task():
    return [
        stop([("%SMSRB", REGEX, TRAINCLIFF)]),
        *settings(), *sender(),
        perform("Label numbers", "Women Textcliff", "%women"),
        perform("Label numbers", "Women Textcliff Receive Only", "%womenro"),
        if_([("%women", MATCH, "*%from*")]),
        *forward("%women,%womenro", WOMEN_SIM),
        END_IF(),
    ]


ADMIN_LABEL = "Traincliff Admin"


SCRIPT_URL = "https://raw.githubusercontent.com/winternitzyy/trainupdates/HEAD/tasker/phone.js"
SCRIPT_MARK = "TRAINCLIFF PHONE SCRIPT"
ROUNDS = 8  # how many times the script can run for one message (a request and its retries)
UNAVAILABLE = ("Traincliff: the Traincliff service is not available now. Please try again in a few "
               "minutes. If it still isn't working, please report it to the Traincliff admin.")

# Fixed JavaScript (no "%" in it, and no "var", which Tasker would copy out as variables).
# Fetch the script again if there is none yet or it is more than 5 minutes old.
JS_DUE = ("setLocal('fetch', (String(global('TcScript')).indexOf('" + SCRIPT_MARK + "') < 0 || "
          "!(Date.now() - Number(global('TcScriptAt')) < 300000)) ? '1' : '0');")
# Keep what was fetched only if it is the script and reads as JavaScript; otherwise keep the old one.
JS_KEEP = ("setGlobal('TcScriptAt', String(Date.now()));"
           "if (/^2/.test(String(local('http_response_code'))) && "
           "String(local('http_data')).indexOf('" + SCRIPT_MARK + "') >= 0) {"
           " try { new Function(String(local('http_data')));"
           " setGlobal('TcScript', String(local('http_data'))); } catch (e) {} }")
JS_RUN = ("try { if (String(global('TcScript')).indexOf('" + SCRIPT_MARK + "') < 0) throw 'no script yet';"
          " eval(String(global('TcScript'))); }"
          " catch (e) { setLocal('err', String(e).slice(0, 200)); setLocal('n', '0'); setLocal('next', 'done'); }")


def runner(kind):
    """The fixed part of a Traincliff task: look up the labels, fetch the phone script from the
    repository (tasker/phone.js) when due, run it, and carry out the steps it gives (texts,
    posts to ntfy, waits), up to ROUNDS times. Everything Traincliff does is in the script, so
    a change to it needs no new import. If the script can't run, a text gets the
    "not available" answer and ntfy gets a NOTE."""
    return [
        set_var("%kind", kind),
        perform("Label numbers", "Traincliff", "%trainlist"),
        perform("Label numbers", ADMIN_LABEL, "%admins"),
        perform("Label numbers", "Women Textcliff", "%women"),
        perform("Label numbers", "Women Textcliff Receive Only", "%womenro"),
        set_var("%womenall", "%women,%womenro"),
        javascriptlet(JS_DUE),
        if_([("%fetch", REGEX, "^1$")]),
        http_get(SCRIPT_URL + "?t=%TIMES"),
        javascriptlet(JS_KEEP),
        END_IF(),
        for_each("%round", ",".join(str(r) for r in range(1, ROUNDS + 1))),
        if_([("%next", NOT_REGEX, "^done$")]),
        javascriptlet(JS_RUN),
        if_([("%n", REGEX, r"^[1-9]\d*$")]),
        for_each("%i", "1:%n"),
        sms("%ad(%i)", "%tx(%i)", WOMEN_SIM, [("%ty(%i)", REGEX, "^SMS$"), ("%si(%i)", REGEX, "^2$")]),
        sms("%ad(%i)", "%tx(%i)", MEN_SIM, [("%ty(%i)", REGEX, "^SMS$"), ("%si(%i)", NOT_REGEX, "^2$")]),
        set_var("%http_response_code", "none", [("%ty(%i)", REGEX, "^POST$")]),
        http_post("%ad(%i)", "%tx(%i)", [("%ty(%i)", REGEX, "^POST$")]),
        set_var("%result", "%http_response_code", [("%ty(%i)", REGEX, "^POST$")]),
        # An alert goes through Traincliff send, which drops a second run while one is sending,
        # so an alert that reaches the phone twice at once is texted once.
        perform("Traincliff send", "%tx(%i)", "", [("%ty(%i)", REGEX, "^ALERT$")]),
        set_var("%secs", "%tx(%i)", [("%ty(%i)", REGEX, "^WAIT$")]),
        wait_var("%secs", [("%ty(%i)", REGEX, "^WAIT$"), ("%secs", REGEX, r"^\d{1,3}$")]),
        END_FOR(),
        END_IF(),
        END_IF(),
        END_FOR(),
        # The script couldn't run: answer a text anyway, and note it on ntfy (no number in it).
        # (An unset variable reads as its own name, "%err", hence "^[^%]".)
        *([*sender(), *reply_sms(UNAVAILABLE, [("%err", REGEX, "^[^%]"), ("%trainlist", MATCH, "*%from*")])]
          if kind == "sms" else []),
        http_post("https://ntfy.sh/%TcTopic", "NOTE phone script error: %err",
                  [("%err", REGEX, "^[^%]"), ("%TcTopic", REGEX, r"^\w")]),
    ]


def alert_task():
    """Everything the checker sends through ntfy (alerts, answers, heartbeat, settings)."""
    return [
        stop([("%message", REGEX, r"^ASK\s")]),  # the phone's own requests, echoed back by ntfy
        set_var("%TcTopic", "%topic", [("%TcTopic", NOT_REGEX, r"^\w"), ("%topic", REGEX, r"^\w")]),
        set_var("%msgid", "%id"),
        *runner("ntfy"),
    ]


def textback_task():
    """A text starting with "Traincliff": the phone script posts it to the checker as
    "ASK <id> <sender code> <text>" (the number stays on the phone) and texts the answer back."""
    return [
        stop([("%SMSRB", NOT_REGEX, TRAINCLIFF)]),
        set_var("%body", "%SMSRB"),
        set_var("%from", "%SMSRF"),
        *runner("sms"),
    ]


def reply_sms(body, cond=None):
    """Text `body` back to the sender: Women from Sim 2, everyone else from Sim 1."""
    cond = cond or []
    return [sms("%from", body, WOMEN_SIM, [("%from", REGEX, PHONE), ("%womenall", MATCH, "*%from*"), *cond]),
            sms("%from", body, MEN_SIM, [("%from", REGEX, PHONE), ("%womenall", NOT_MATCH, "*%from*"), *cond])]


# ------------------------------------------------------------------ project

def task(tid, name, actions):
    t = el("Task", sr=f"task{tid}")
    sub(t, "cdate", STAMP)
    sub(t, "edate", STAMP)
    sub(t, "id", str(tid))
    sub(t, "nme", name)
    sub(t, "pri", "100")
    run_both(t)
    for n, a in enumerate(actions):
        # Tasker's importer wants sr first (sr="act0" ve="7"), as in its own exports.
        ve = a.attrib.pop("ve", "7")
        a.attrib.pop("sr", None)
        a.attrib.update({"sr": f"act{n}", "ve": ve})
        t.append(a)
    return t


def run_both(t):
    """Collision handling "Run Both Together": two answers (or alerts) arriving at once each
    get handled, instead of Tasker dropping the second while the first is still running."""
    if t.find("rty") is None:
        rty = el("rty", "2")
        pri = t.find("pri")
        t.insert(list(t).index(pri) + 1 if pri is not None else len(t), rty)
    return t


def sms_profile(pid, name, tid):
    p = el("Profile", sr=f"prof{pid}", ve="2")
    for tag, text in (("cdate", STAMP), ("edate", STAMP), ("id", str(pid)), ("mid0", str(tid)), ("nme", name)):
        sub(p, tag, text)
    e = sub(p, "Event", sr="con0", ve="2")
    sub(e, "code", "7")
    sub(e, "pri", "0")
    e.extend([i(0), s(1), s(2), s(3), s(4)])
    return p


def ntfy_event_profile(pid, name, tid):
    """Intent Received for ntfy messages, laid out exactly like the phone's own working profile
    (arg1 and arg2 are numbers, arg3 and arg4 text)."""
    p = el("Profile", sr=f"prof{pid}", ve="2")
    for tag, text in (("cdate", STAMP), ("edate", STAMP), ("id", str(pid)), ("mid0", str(tid)), ("nme", name)):
        sub(p, tag, text)
    e = sub(p, "Event", sr="con0", ve="2")
    sub(e, "code", "599")
    sub(e, "pri", "0")
    e.extend([s(0, "io.heckel.ntfy.MESSAGE_RECEIVED"), i(1), i(2), s(3), s(4)])
    return p


ORIGINAL = os.path.join(ROOT, "tasker", "textcliff_original.xml")


def original_textcliff(tid):
    """The Men / Women Textcliff task as it was before the text-back (fixed keyword, bounce
    and footer, no settings), with one step added at the top: a Traincliff request is not
    a Textcliff message, so stop (no forwarding and no bounce)."""
    old = next(t for t in ET.parse(ORIGINAL).getroot().findall("Task") if t.findtext("id") == str(tid))
    actions = [stop([("%SMSRB", REGEX, TRAINCLIFF)])] + old.findall("Action")
    return task(tid, old.findtext("nme"), actions)


def original_profile(pid):
    return next(p for p in ET.parse(ORIGINAL).getroot().findall("Profile") if p.findtext("id") == str(pid))


def main():
    old = ET.parse(PROJECT).getroot()
    keep = {t.findtext("id"): t for t in old.findall("Task") if t.findtext("id") in {"901", "906", "903", "905", "904"}}
    ntfy_profile = ntfy_event_profile(911, "Traincliff", 907)

    root = el("TaskerData", sr="", dvi="1", tv=old.get("tv", "6.3.13"))
    project = sub(root, "Project", sr="proj0", ve="2")
    sub(project, "cdate", STAMP)
    sub(project, "name", "Textcliff")
    sub(project, "pids", "910,912,911,913")
    sub(project, "tids", "901,902,908,906,907,909,903,905,904")
    # Textcliff stays as it was for now (USE_SETTINGS = False); the settings version is
    # men_task() / women_task(), to switch on later.
    root.append(sms_profile(910, "Men Textcliff", 902) if USE_SETTINGS else original_profile(910))
    root.append(sms_profile(912, "Women Textcliff", 908) if USE_SETTINGS else original_profile(912))
    root.append(ntfy_profile)
    root.append(sms_profile(913, "Traincliff text-back", 909))
    root.append(keep["901"])
    root.append(task(902, "Men Textcliff", men_task()) if USE_SETTINGS else original_textcliff(902))
    root.append(task(908, "Women Textcliff", women_task()) if USE_SETTINGS else original_textcliff(908))
    root.append(keep["906"])
    root.append(task(907, "Traincliff alert", alert_task()))
    root.append(task(909, "Traincliff text-back", textback_task()))
    for tid in ("903", "905", "904"):
        root.append(keep[tid])
    with open(PROJECT, "wb") as f:
        f.write(ET.tostring(root, encoding="utf-8", xml_declaration=False))
    print(f"Wrote {PROJECT}")

    # Traincliff on its own, for a phone whose Textcliff runs on its own profiles: no Men /
    # Women Textcliff profiles, so nothing is forwarded twice.
    tc = el("TaskerData", sr="", dvi="1", tv=old.get("tv", "6.3.13"))
    project = sub(tc, "Project", sr="proj0", ve="2")
    sub(project, "cdate", STAMP)
    sub(project, "name", "Traincliff")
    sub(project, "pids", "911,913")
    sub(project, "tids", "901,906,907,909")
    tc.append(ntfy_profile)
    tc.append(sms_profile(913, "Traincliff text-back", 909))
    tc.append(run_both(copy.deepcopy(keep["901"])))
    # Traincliff send keeps Tasker's default (a second run while one is sending is dropped), so
    # an alert that reaches the phone twice is only texted once.
    tc.append(keep["906"])
    tc.append(task(907, "Traincliff alert", alert_task()))
    tc.append(task(909, "Traincliff text-back", textback_task()))
    with open(TRAINCLIFF_ONLY, "wb") as f:
        f.write(ET.tostring(tc, encoding="utf-8", xml_declaration=False))
    print(f"Wrote {TRAINCLIFF_ONLY}")


if __name__ == "__main__":
    main()
