"""Send an SMS when c2c or the Suffragette line has problems.

Checks the TfL Unified API for line status, then texts you when a line's
status changes, for example from Good Service to Severe Delays
and back again. It saves the last status it saw so it does not text you
about the same problem twice.

Texts go out one of two ways:
  NTFY_TOPIC       If set, each text is published to this ntfy topic, and a
                   phone running ntfy + Tasker sends it as an SMS from its SIM.
  NTFY_SERVER      Optional, defaults to "https://ntfy.sh".
  NTFY_TOKEN       Optional access token, if the topic is protected.
  PURESMS_API_KEY, PURESMS_SENDER, ALERT_TO_NUMBER
      Used when NTFY_TOPIC is not set, or as a backup if ntfy can't be
      reached. PURESMS_SENDER is a sender set up in your PureSMS dashboard.
      ALERT_TO_NUMBER is in +44 format; separate several with commas.

Environment variables:
  TFL_APP_KEY      Optional TfL API key (higher rate limits).
  C2C_WEBSITE      Live c2c status comes from c2c's own website (the status
                   box on c2c-online.co.uk), which is usually first to report
                   problems. On by default; set to "0" to use TfL only.
  NR_INCIDENTS_KEY Optional Rail Data Marketplace key for National Rail's
                   Knowledgebase Incidents feed. When set, c2c alerts use
                   National Rail's explanation, and the weekend preview takes
                   c2c planned works from National Rail. TfL is the fallback.
  NR_LDB_KEY       Optional Rail Data Marketplace key for National Rail's staff
                   departure boards. When set, c2c texts list the next trains
                   WCF-BKG and BKG-STO both ways (for the Suffragette line, TfL is the fallback).
  TRAIN_LINES      Optional, defaults to "c2c,suffragette".
  STATE_FILE       Optional, defaults to "state.json".
  DRY_RUN          If set to "1", print messages instead of sending them.
  TEST_SMS         If set to "1", only send a test SMS with the current status.
  WEEKLY_PREVIEW   If set to "1", only send the coming weekend's preview now.
  TEST_BOARDS      If set to "1", only send what the board alert would say now.
  TEST_ASK         Only print the text-back reply to this text, e.g. "Traincliff WCF to STO".
                   Texts separated by "|" are one person's conversation, e.g.
                   "Traincliff WCF 7:30 | Traincliff earlier".
  SEND_SETTINGS    If set to "1", only send the Tasker settings to the phone now.
  TEST_AFTER_SHABBAT  If set to "1", only send a test of the after-Shabbat text,
                   using an example disruption if every line is running normally.
  RUN_MINUTES      Keep checking for this many minutes (default 0 = check once).
  CHECK_SECONDS    Seconds between checks when looping (default 60).
  QUIET_HOURS      UK-time window with no checks, e.g. "00:00-05:00" (default).
                   Set to "" to check around the clock.
  MORNING_REMINDER UK time of the daily text for lines still disrupted, "06:30" (default); "" for none.
  SHABBAT          No texts over Shabbat and Yom Tov in Westcliff-on-Sea, from
                   candle lighting until the end; then one text if a line is
                   still disrupted. On by default; set to "0" to turn off.
  SHABBAT_CANDLE_MINUTES  Minutes before sunset for candle lighting (default 18).
  SHABBAT_END_MINUTES     Minutes after sunset when Shabbat/Yom Tov ends (default 72).
  SHABBAT_MARGIN_MINUTES  Extra minutes added before and after (default 5).
"""

import hashlib
import json
import re
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import c2c_status
import live_trains
import textback
import nr_incidents
import shabbat
import timing

TFL_URL = "https://api.tfl.gov.uk/Line/{lines}/Status"
TFL_RANGE_URL = "https://api.tfl.gov.uk/Line/{lines}/Status/{start}/to/{end}"
UK = ZoneInfo("Europe/London")
PURESMS_URL = "https://connect-api.divergent.cloud/sms/send"
NTFY_SERVER = "https://ntfy.sh"
GOOD_SERVICE = 10
NR_OPERATORS = {"c2c": "CC"}  # TfL line id -> National Rail operator code
SMS_PREFIX = "Traincliff Alerts: "
BOARDS_INTRO = "This is currently displayed on the departure boards: "
# Who would normally announce a disruption on each line, for board alerts.
ANNOUNCER = {"c2c": "c2c", "suffragette": "TfL"}
BOARD_CLEAR_MINUTES = 15
USER_AGENT = "trainupdates/1.0 (+https://github.com/winternitzyy/trainupdates)"


def fetch_statuses(lines, app_key=None, day=None):
    """Current status, or the planned status for a whole day if given."""
    if day:
        url = TFL_RANGE_URL.format(lines=",".join(lines), start=f"{day:%Y-%m-%d}T00:00",
                                   end=f"{day:%Y-%m-%d}T23:59")
    else:
        url = TFL_URL.format(lines=",".join(lines))
    if app_key:
        url += "?" + urllib.parse.urlencode({"app_key": app_key})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with open_url(req) as resp:
        return parse_statuses(json.load(resp))


def open_url(req):
    """urlopen that prints the response body on HTTP errors, to make failures readable."""
    try:
        return urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:500]
        print(f"HTTP {e.code} from {req.full_url.split('?')[0]}: {body}", file=sys.stderr)
        raise


def parse_statuses(data):
    """Map line id -> {"name", "ok", "summary", "reasons"} from a TfL response."""
    result = {}
    for line in data:
        statuses = line.get("lineStatuses") or []
        ok = all(s.get("statusSeverity") == GOOD_SERVICE for s in statuses)
        descriptions = sorted({s.get("statusSeverityDescription", "Unknown") for s in statuses
                               if ok or s.get("statusSeverity") != GOOD_SERVICE})
        reasons, kinds = [], {}
        for s in statuses:
            reason = strip_line_name((s.get("reason") or "").strip(), line)
            if reason and reason not in reasons:
                reasons.append(reason)
                kinds[reason] = s.get("statusSeverityDescription", "Unknown")
        result[line["id"]] = {
            "name": line.get("name", line["id"]),
            "ok": ok,
            "summary": ", ".join(descriptions) or "Unknown",
            "reasons": reasons,
            "kinds": kinds,  # each reason's own status, e.g. "Part Closure"
            "since": None if ok else disruption_start(statuses),
        }
    return result


def _parse_tfl_time(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=ZoneInfo("UTC"))


def disruption_start(statuses):
    """Earliest time TfL says a non-Good-Service status began, as ISO text, or None."""
    starts = []
    for s in statuses:
        if s.get("statusSeverity") == GOOD_SERVICE:
            continue
        times = [_parse_tfl_time(p.get("fromDate")) for p in s.get("validityPeriods") or []]
        times.append(_parse_tfl_time((s.get("disruption") or {}).get("created")))
        times.append(_parse_tfl_time(s.get("created")))
        starts += [t for t in times if t and t.year > 2000]
    return min(starts).isoformat() if starts else None


def is_planned(status):
    """A planned closure or works with named days (e.g. "Sunday 27, Monday 28 and Tuesday 29
    December, no service between ..."): its "since" is only when TfL posted the notice, so
    "Planned Closure since Tue 11:56" would read as if the line had been shut since Tuesday."""
    return "planned" in status.get("summary", "").lower() or bool(notice_dates(status))


def since_text(status):
    """" since Sat 14:32", or "" (no start time, or a planned notice)."""
    if not status.get("since") or is_planned(status):
        return ""
    return f" since {datetime.fromisoformat(status['since']).astimezone(UK):%a %H:%M}"


def format_still_disrupted(status, limit=400):
    """"c2c: Severe Delays since Sat 14:32. Signal failure at Upminster. Still disrupted." """
    text = f"{status['name']}: {status['summary']}" + since_text(status) + "."
    if shown_reasons(status):
        text += " " + " ".join(shown_reasons(status))
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text + " Still disrupted." + (" " + status["live"] if status.get("live") else "")


def strip_line_name(reason, line):
    """Drop TfL's leading "SUFFRAGETTE LINE:" or "C2C:" since the text already names the line."""
    for name in {line.get("name", ""), line["id"]}:
        if name:
            reason = re.sub(rf"^{re.escape(name)}(\s+line)?\s*:\s*", "", reason, flags=re.I)
    return reason


FOR_UPDATES = 'Text back "Traincliff" for the current status and more details.'


def _hhmm(digits):
    return f"{digits[:2]}:{digits[2:]}"


def train_changes(status):
    """For a planned Reduced Service, which trains are affected, from TfL's "the 0548 train
    from Barking Riverside to Gospel Oak ... will not run" / "will terminate at Upper Holloway":
    "05:48 and 06:24 trains not running", "23:03 train terminating at Upper Holloway"."""
    parts = []
    for sentence in _sentences(all_reasons(status)):
        times = [_hhmm(t) for t in re.findall(r"\bthe (\d{4}) train\b", sentence, re.I)]
        if not times:
            continue
        trains = " and ".join([", ".join(times[:-1]), times[-1]] if len(times) > 1 else times)
        noun = "trains" if len(times) > 1 else "train"
        end = re.search(r"will terminate at ([A-Z][A-Za-z' ]+?)(?: at \d{4}|[.,]|$)", sentence)
        if re.search(r"will not run|cancelled", sentence, re.I):
            parts.append(f"{trains} {noun} not running")
        elif end:
            parts.append(f"{trains} {noun} terminating at {end.group(1)}")
    return ", ".join(parts)


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
DAY_LIST = re.compile(r"((?:\b\d{1,2}(?:st|nd|rd|th)?\b(?:\s*,\s*|\s+and\s+|\s+to\s+|\s*-\s*|\s+)?)+)"
                      r"(" + "|".join(MONTHS) + r")\b", re.I)


def notice_dates(status, today=None):
    """The days a planned notice is for, from TfL's "Tuesday 15, Wednesday 16 and Friday 18
    December, ..." / "15 to 18 December": a sorted list of dates (empty if none are named)."""
    today = today or datetime.now(UK).date()
    text = re.sub(r"\b(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\b", " ", " ".join(all_reasons(status)), flags=re.I)
    days = set()
    for nums, month in DAY_LIST.findall(text):
        m = MONTHS.index(month.lower()) + 1
        year = today.year + (1 if m < today.month - 6 else -1 if m > today.month + 6 else 0)
        found = [int(n) for n in re.findall(r"\d{1,2}", nums)]
        if re.search(r"\d\s*(?:to|-)\s*\d", nums) and len(found) == 2:
            found = list(range(found[0], found[1] + 1))
        for d in found:
            try:
                days.add(date(year, m, d))
            except ValueError:
                pass
    return sorted(days)


def planned_notice(status, today=None):
    """A planned Reduced Service that names its trains and days, e.g. the 05:48 and 06:24 not
    running Tue 15 - Fri 18 Dec. TfL only shows such a notice around the trains' times each day,
    so it is texted once, with its days, and not as a new disruption every morning.
    Returns (trains, dates) or None."""
    if status.get("ok", True) or "reduced service" not in status["summary"].lower():
        return None
    trains, dates = train_changes(status), notice_dates(status, today)
    return (trains, dates) if trains and dates else None


def describe_dates(dates):
    """Tue 15 - Fri 18 Dec / Tue 15 Dec / Mon 29 Dec - Fri 2 Jan."""
    first, last = dates[0], dates[-1]
    if first == last:
        return f"{first:%a} {first.day} {first:%b}"
    start = f"{first:%a} {first.day}" + ("" if first.month == last.month else f" {first:%b}")
    return f"{start} - {last:%a} {last.day} {last:%b}"


def _sentences(reasons):
    return [x for r in reasons for x in re.split(r"(?<=[.!?])\s+", r) if x.strip()]


def short_problem(status, since=False, today=None):
    """The alert text: the status and, for c2c, c2c's own one-line headline; the details are
    in the text-back reply, e.g. c2c: Minor disruption. Cancellations to services on all routes -
    Text back ... / Suffragette: Minor Delays - Text back ..."""
    text = f"{status['name']}: {status['summary']}"
    if since:
        text += since_text(status)
    titles = [t.rstrip(".") for t in status.get("titles") or []]
    if titles:
        text += ". " + ". ".join(titles)
    elif "reduced service" in status["summary"].lower() and train_changes(status):
        text += ". " + train_changes(status)
        if planned_notice(status, today):
            text += " " + describe_dates(planned_notice(status, today)[1])
    return f"{text} - {FOR_UPDATES}"


def all_reasons(status):
    """TfL's or c2c's reasons and National Rail's explanation, whichever is shown."""
    return list(status["reasons"]) + list(status.get("nr_reasons") or [])


def build_messages(previous, current, now=None):
    """Return SMS texts for lines whose status changed since the last run: one text when a
    disruption starts (people text Traincliff for updates after that) and one when the line is
    back to Good Service. Nothing while it stays disrupted; the morning text covers that.
    A disrupted line keeps "alerted", when its start was texted."""
    now = now or datetime.now(UK)
    messages = []
    for line_id, status in current.items():
        if line_id.startswith("_"):
            continue
        before = previous.get(line_id)
        notice = planned_notice(status, now.date())
        # A planned notice already texted, kept on the line until its last day: {trains, until, alerted}.
        known = (before or {}).get("planned_notice")
        if known and known.get("until", "") < now.date().isoformat():
            known = None
        if known:
            status["planned_notice"] = known
        if status["ok"]:
            if before is not None and not before["ok"] and not before.get("planned"):
                messages.append(f"{status['name']}: back to Good Service.")
        elif before is None or before["ok"]:
            # Starts now (or on the first run, a line that already has problems).
            if notice and known and known.get("trains") == notice[0]:
                status["alerted"] = known["alerted"]  # the same planned notice back for another day
            else:
                messages.append(short_problem(status, today=now.date()))
                status["alerted"] = now.isoformat()
            if notice:
                status["planned"] = True
                status["planned_notice"] = {"trains": notice[0], "until": notice[1][-1].isoformat(),
                                            "alerted": status["alerted"]}
        else:
            if before.get("alerted"):
                status["alerted"] = before["alerted"]
            if before.get("planned") and notice:
                status["planned"] = True
            elif before.get("planned"):
                # A planned notice turned into some other disruption: text that.
                messages.append(short_problem(status, today=now.date()))
                status["alerted"] = now.isoformat()
    return messages


# Ticket advice ("Tickets are being accepted on London Underground...") isn't texted.
TICKET_ADVICE = re.compile(r"ticket acceptance|\btickets?\b.{0,80}\b(accepted|valid)\b|"
                           r"\baccept\w*\b.{0,40}\btickets?\b|\b(use|travel)\b.{0,30}\btickets?\b", re.I)


def drop_ticket_advice(reason):
    """`reason` without its sentences about which tickets are accepted where."""
    if reason.startswith("http"):
        return reason
    kept = [x for x in re.split(r"(?<=[.!?])\s+", reason) if not TICKET_ADVICE.search(x)]
    return " ".join(kept).strip()


def shown_reasons(status):
    """National Rail's explanation if we have one, otherwise TfL's reason, as sentences,
    without ticket advice."""
    reasons = [r for r in map(drop_ticket_advice, status.get("nr_reasons") or status["reasons"]) if r]
    return [r if r.endswith((".", "!", "?")) or r.startswith("http") else r + "." for r in reasons]


def format_problem(status, limit=600):
    text = f"{status['name']}: {status['summary']}."
    if shown_reasons(status):
        text += " " + " ".join(shown_reasons(status))
    text = text if len(text) <= limit else text[: limit - 3] + "..."
    return text + (" " + status["live"] if status.get("live") else "")


def add_live_trains(current, previous=None, every_line=False):
    """Add how the next trains on our journey are running to each disrupted line,
    and to each line that was disrupted at the last check (it may have just recovered)."""
    previous = previous or {}
    for line_id, status in current.items():
        was_bad = not (previous.get(line_id) or {}).get("ok", True)
        if not line_id.startswith("_") and (every_line or not status["ok"] or was_bad):
            live = live_trains.check(line_id, app_key=os.environ.get("TFL_APP_KEY"))
            if live and not status["ok"]:
                live = BOARDS_INTRO + live
            status["live"] = live
    return current


def drop_live_trains(current):
    """The live board text is only for the text being sent; don't keep it."""
    for line_id, status in current.items():
        if not line_id.startswith("_"):
            status.pop("live", None)
    return current


def send_sms(body, api_key, sender, to_number):
    data = json.dumps({"sender": sender, "recipient": to_number, "content": body}).encode()
    req = urllib.request.Request(PURESMS_URL, data=data, method="POST")
    req.add_header("X-Api-Key", api_key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", USER_AGENT)
    with open_url(req) as resp:
        resp.read()


def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path, state):
    with open(path, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)


def in_quiet_hours(window, now=None):
    """True if UK local time is inside window "HH:MM-HH:MM" (may cross midnight)."""
    if not window:
        return False
    now = now or datetime.now(UK)
    start, end = (datetime.strptime(t.strip(), "%H:%M").time() for t in window.split("-"))
    t = now.time()
    return start <= t < end if start < end else t >= start or t < end


def morning_due(now, last_sent, at):
    """True for an hour from `at` ("HH:MM", UK time) until today's morning reminder is sent."""
    if not at or last_sent == now.date().isoformat():
        return False
    start = datetime.combine(now.date(), datetime.strptime(at, "%H:%M").time(), now.tzinfo)
    return start <= now < start + timedelta(hours=1)


def only_planned_works(status):
    """True if all a line has is planned works: called "Planned ...", or every notice names its
    own days (e.g. "Sunday 27, Monday 28 and Tuesday 29 December, no service between ...").
    Those were texted with their dates when they started, so no morning text repeats them."""
    if "planned" in (status.get("summary") or "").lower():
        return True
    reasons = status.get("reasons") or []
    return bool(reasons) and all(notice_dates({"reasons": [r]}) for r in reasons)


def send_morning(state, dry_run, now=None):
    """Each morning, one text for lines that are still disrupted (a disruption is only texted
    when it starts and when it ends). Not for one whose start was already texted this morning."""
    now = now or datetime.now(UK)
    current = {k: v for k, v in state.items() if not k.startswith("_")}
    disrupted = {k: dict(v) for k, v in current.items() if not v.get("ok", True) and not v.get("planned")
                 and not only_planned_works(v)
                 and not (v.get("alerted") and datetime.fromisoformat(v["alerted"]).date() == now.date())}
    if not disrupted:
        return
    send_all(["Morning update: " + " ".join(short_problem(s, since=True)[:-len(" - " + FOR_UPDATES)] + "."
                                            for s in disrupted.values()) + " " + FOR_UPDATES], dry_run)


def coming_weekend(now):
    """Saturday and Sunday of the coming weekend."""
    saturday = (now + timedelta(days=(5 - now.weekday()) % 7 or 7)).date()
    return [saturday, saturday + timedelta(days=1)]


def weekly_due(now, last_sent):
    """True from Thursday 18:00 UK time until that week's weekend preview is sent."""
    week = now.strftime("%G-W%V")
    return now.weekday() == 3 and now.hour >= 18 and last_sent != week


_DAY = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\s+\d{1,2}(?:st|nd|rd|th)?"
# "Sunday 18 October, " or a list of days: "Sunday 27, Monday 28 and Tuesday 29 December, "
LEADING_DATE = re.compile(
    rf"^{_DAY}(?:\s*(?:,|and)\s*{_DAY})*\s+[A-Za-z]+(?:\s+\d{{4}})?\s*[,:.-]?\s*", re.I)


def strip_leading_date(reason):
    """Drop a leading "Sunday 18 October," since the message already says which day."""
    rest = LEADING_DATE.sub("", reason, count=1)
    return rest[:1].upper() + rest[1:] if rest else reason


def for_day(reason, day):
    """False for a notice whose own days (named in its first sentence, e.g. "Christmas Day,
    25 December, and Boxing Day, 26 December, no service ...") don't include `day`."""
    first = re.split(r"(?<=[.!?])\s+", reason, maxsplit=1)[0]
    dates = notice_dates({"reasons": [first]}, day)
    return not dates or day in dates


def describe_day(status, day=None):
    """What one line looks like on one day, without the line's name. Given the day, notices
    for other days are left out (TfL lists them all), with their statuses."""
    if status["ok"]:
        return "running normally, no planned works."
    reasons = status["reasons"]
    summary = status["summary"]
    if day:
        today = [r for r in reasons if for_day(r, day)]
        kinds = status.get("kinds") or {}
        if today and len(today) < len(reasons) and all(r in kinds for r in today):
            summary = ", ".join(dict.fromkeys(kinds[r] for r in today))
        reasons = today or reasons
    reasons = [r if r.endswith((".", "!", "?")) else r + "."
               for r in (strip_leading_date(r) for r in reasons)]
    text = " ".join([f"{summary}."] + reasons)
    return text if len(text) <= 400 else text[:397] + "..."


def format_weekly(days_statuses):
    """One entry per line. Lines whose works are dated themselves (National Rail)
    list each work once; others say "Sat: ... Sun: ..." unless both days match."""
    days = [d for d, _ in days_statuses]
    span = f"{days[0]:%a %-d}" + (f" & {days[-1]:%a %-d %b}" if len(days) > 1 else f" {days[0]:%b}")
    parts = [f"Train status for the coming weekend ({span})."]
    for line_id, first in days_statuses[0][1].items():
        per_day = [statuses[line_id] for _, statuses in days_statuses if line_id in statuses]
        if first.get("nr_planned"):
            works = list(dict.fromkeys(r for st in per_day for r in st["reasons"]))
            text = ("Planned works. " + " ".join(w if w.endswith((".", "!", "?")) else w + "." for w in works)
                    if works else "running normally, no planned works.")
        else:
            texts = [describe_day(st, d) for d, st in zip(days, per_day)]
            if len(set(texts)) == 1:
                text = texts[0]
            else:
                text = " ".join(f"{d:%a}: {t}" for d, t in zip(days, texts))
        parts.append(f"{first['name']}: {text}")
    return "\n".join(parts)


def add_nr_planned_works(day, statuses):
    """Replace TfL's planned status with National Rail's planned works where we can."""
    if not nr_incidents.configured():
        return statuses
    try:
        incidents = nr_incidents.get()
    except Exception as e:  # keep TfL's view if National Rail is unavailable
        print(f"National Rail feed unavailable, using TfL: {e}", file=sys.stderr, flush=True)
        return statuses
    for line_id, code in NR_OPERATORS.items():
        if line_id in statuses:
            works = nr_incidents.planned_on(nr_incidents.for_operator(incidents, code), day, UK)
            summaries = list(dict.fromkeys(w["summary"] for w in works))
            statuses[line_id] = dict(statuses[line_id], ok=not works, summary="Planned works",
                                     reasons=summaries, nr_reasons=None, nr_planned=True)
    return statuses


def send_weekly(lines, days, dry_run):
    key = os.environ.get("TFL_APP_KEY")
    send_all([format_weekly([(d, add_nr_planned_works(d, fetch_statuses(lines, key, day=d)))
                             for d in days])], dry_run)


C2C_KEEP_MINUTES = 15  # how long to trust the last c2c reading if the website is down


def apply_c2c_website(current, previous, now=None):
    """Replace TfL's c2c status with c2c's own. If c2c's website can't be read,
    keep the last c2c reading for a while so a blip doesn't look like a change."""
    if "c2c" not in current or os.environ.get("C2C_WEBSITE", "1") == "0":
        return current
    now = now or datetime.now(UK)
    before = (previous or {}).get("c2c") or {}
    try:
        status = c2c_status.to_status(c2c_status.fetch())
    except Exception as e:
        fetched = before.get("fetched")
        if before.get("source") == "c2c" and fetched and \
                now - datetime.fromisoformat(fetched) < timedelta(minutes=C2C_KEEP_MINUTES):
            print(f"c2c website unavailable, keeping last reading: {e}", file=sys.stderr, flush=True)
            current["c2c"] = dict(before)
        else:
            print(f"c2c website unavailable, using TfL: {e}", file=sys.stderr, flush=True)
        return current
    status["fetched"] = now.isoformat()
    tfl = current["c2c"]
    # What TfL says, so a c2c route badge alone can be checked against it (see off_route).
    status["tfl"] = {"ok": tfl.get("ok", True), "text": " ".join([tfl.get("summary") or ""] + all_reasons(tfl))}
    if not status["ok"]:
        # Keep the time we first saw this disruption (National Rail may refine it).
        status["since"] = before.get("since") if not before.get("ok", True) and before.get("since") \
            else now.isoformat()
    current["c2c"] = status
    return current


def add_nr_explanations(current, now=None):
    """For disrupted lines, add National Rail's summary of what is happening."""
    if not nr_incidents.configured():
        return current
    disrupted = [l for l in NR_OPERATORS if l in current and not current[l]["ok"]]
    if not disrupted:
        return current
    try:
        incidents = nr_incidents.get()
    except Exception as e:  # texts fall back to TfL's reason
        print(f"National Rail feed unavailable, using TfL: {e}", file=sys.stderr, flush=True)
        return current
    now = now or datetime.now(UK)
    for line_id in disrupted:
        active = nr_incidents.active_unplanned(nr_incidents.for_operator(incidents, NR_OPERATORS[line_id]), now)
        current[line_id]["nr_seen"] = list(dict.fromkeys(i["summary"] for i in active))
        if active:
            if current[line_id].get("source") != "c2c":
                current[line_id]["nr_reasons"] = list(dict.fromkeys(i["summary"] for i in active))
            if active[0]["start"]:
                current[line_id]["since"] = active[0]["start"].isoformat()
    return current


# c2c problems that only touch the long routes (via Rainham, or via Ockendon/Tilbury) don't
# affect our Basildon-line trains, so they aren't texted. Places only on those routes:
OFF_ROUTE = ["Rainham", "Purfleet", "Grays", "Tilbury", "Ockendon", "Chafford Hundred",
             "Stanford-le-Hope", "Stanford le Hope", "Dagenham Dock"]
# Places on our trains' way (or the whole network): a problem naming any of them is texted.
ON_ROUTE = ["Westcliff", "Southend", "Leigh", "Chalkwell", "Benfleet", "Basildon", "Laindon",
            "West Horndon", "Shoeburyness", "Thorpe Bay", "Fenchurch", "Limehouse", "West Ham",
            "all routes", "all lines", "all services", "whole", "entire", "network", "Basildon line"]


def only_off_route(text):
    """True if `text` names places only on the long routes (and nothing on our way)."""
    named = lambda places: any(re.search(r"\b" + re.escape(p) + r"\b", text, re.I) for p in places)
    return named(OFF_ROUTE) and not named(ON_ROUTE)


def confirmed_elsewhere(status):
    """True if TfL or National Rail also report a c2c problem that isn't only on the long routes."""
    tfl = status.get("tfl") or {}
    if not tfl.get("ok", True) and not only_off_route(tfl.get("text") or ""):
        return True
    return any(not only_off_route(summary) for summary in status.get("nr_seen") or [])


def off_route(status):
    """True if a c2c problem only affects the long routes, not the Basildon line."""
    if status.get("ok", True):
        return False
    text = " ".join([status.get("summary") or ""] + all_reasons(status))
    routes = status.get("routes")
    if routes:  # c2c's website says which routes are affected
        if "basildon" not in routes:
            return True
        # c2c also marks the Basildon route, but the problem only names places on the long
        # routes (e.g. "Delays to services via Tilbury Town"): text it only if TfL or National
        # Rail report it as well.
        return only_off_route(text) and not confirmed_elsewhere(status)
    return only_off_route(text)


def basildon_line_only(current):
    """Treat a c2c problem that only affects the long routes as Good Service."""
    status = current.get("c2c")
    if status and off_route(status):
        print(f"c2c: not on the Basildon line, not texted: {' '.join(all_reasons(status))[:200]}", flush=True)
        current["c2c"] = {"name": status.get("name", "c2c"), "ok": True, "summary": "Good Service",
                          "reasons": [], "since": None, "source": status.get("source"),
                          "fetched": status.get("fetched")}
    return current


# The Suffragette line in order; our trains only use South Tottenham to Barking.
SUFFRAGETTE_STATIONS = ["Gospel Oak", "Upper Holloway", "Crouch Hill", "Harringay Green Lanes",
                        "South Tottenham", "Blackhorse Road", "Walthamstow Queens Road",
                        "Leyton Midland Road", "Leytonstone High Road", "Wanstead Park",
                        "Woodgrange Park", "Barking", "Barking Riverside"]
OUR_STRETCH = (SUFFRAGETTE_STATIONS.index("South Tottenham"), SUFFRAGETTE_STATIONS.index("Barking"))
_STATION_RE = "|".join(re.escape(s) for s in sorted(SUFFRAGETTE_STATIONS, key=len, reverse=True))
SECTION = re.compile(rf"between ({_STATION_RE}) and ({_STATION_RE})\b", re.I)
REST_OF_LINE = re.compile(r"(delays|reduced service)[a-z ]{0,30} on (the )?rest of (the )?line", re.I)


def _reason_off_stretch(reason):
    """True if this reason names only sections outside South Tottenham - Barking (and the rest
    of the line isn't delayed). A reason naming no section counts as on our stretch."""
    text = reason.replace("'", "").replace("\u2019", "")
    if _only_cuts_far_end(text):
        return True
    sections = SECTION.findall(text)
    if not sections or REST_OF_LINE.search(text):
        return False
    lo, hi = OUR_STRETCH
    index = {s.lower(): n for n, s in enumerate(SUFFRAGETTE_STATIONS)}
    for a, b in sections:
        x, y = sorted((index[a.lower()], index[b.lower()]))
        if max(x, lo) < min(y, hi):  # shares at least one stop-to-stop part of our stretch
            return False
    return True


TERMINATES = re.compile(rf"\bthe \d{{4}} train from ({_STATION_RE}) to ({_STATION_RE}) will terminate at "
                        rf"({_STATION_RE})\b", re.I)


def _only_cuts_far_end(text):
    """True for a notice that only has trains terminating early beyond our stretch, e.g. "the 2303
    train from Barking Riverside to Gospel Oak will terminate at Upper Holloway": it still runs
    South Tottenham - Barking."""
    found = TERMINATES.findall(text)
    if not found or re.search(r"will not run|cancelled|no service", text, re.I):
        return False
    if len(found) != len(re.findall(r"\bthe \d{4} train\b", text, re.I)):
        return False  # some other train change too
    index = {s.lower(): n for n, s in enumerate(SUFFRAGETTE_STATIONS)}
    lo, hi = OUR_STRETCH
    for frm, to, end in found:
        frm, to, end = index[frm.lower()], index[to.lower()], index[end.lower()]
        westbound = frm > to
        if (westbound and end > lo) or (not westbound and end < hi):
            return False  # it stops short before getting through our stretch
    return True


def suffragette_off_stretch(status):
    """True if a Suffragette problem doesn't touch South Tottenham - Barking, e.g. only
    "No service between Barking and Barking Riverside" or "between Gospel Oak and Upper Holloway"."""
    if status.get("ok", True):
        return False
    reasons = all_reasons(status)
    return bool(reasons) and all(_reason_off_stretch(r) for r in reasons)


def our_stretch_only(current):
    """Treat a Suffragette problem away from South Tottenham - Barking as Good Service for the
    alerts. (The text-back status still shows it.)"""
    status = current.get("suffragette")
    if status and suffragette_off_stretch(status):
        print(f"Suffragette: not between STO and BKG, not texted: {' '.join(all_reasons(status))[:200]}",
              flush=True)
        current["suffragette"] = {"name": status.get("name", "Suffragette"), "ok": True,
                                  "summary": "Good Service", "reasons": [], "since": None}
    return current


def send_ntfy(body, topic, server=None, token=None, headers=None):
    url = f"{(server or NTFY_SERVER).rstrip('/')}/{urllib.parse.quote(topic)}"
    req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST")
    req.add_header("User-Agent", USER_AGENT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with open_url(req) as resp:
        resp.read()


def send_puresms(body):
    api_key = os.environ["PURESMS_API_KEY"]
    sender = os.environ["PURESMS_SENDER"]
    for to in [n.strip() for n in os.environ["ALERT_TO_NUMBER"].split(",") if n.strip()]:
        send_sms(body, api_key, sender, to)


def puresms_configured():
    return all(os.environ.get(k) for k in ("PURESMS_API_KEY", "PURESMS_SENDER", "ALERT_TO_NUMBER"))


# Characters outside the standard SMS alphabet make a text use 70-character parts
# instead of 160, and some phones won't send long texts like that.
PLAIN = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
         "\u2026": "...", "\u2192": " to ", "\u00a0": " ", "\u2022": "-"}


def plain_text(body):
    """Swap curly quotes, long dashes and the like for plain characters."""
    return "".join(PLAIN.get(c, c) for c in body)


def send_all(messages, dry_run):
    topic = os.environ.get("NTFY_TOPIC")
    for m in messages:
        body = plain_text(SMS_PREFIX + m)
        if dry_run:
            print(f"[DRY RUN] SMS via {'ntfy' if topic else 'PureSMS'}: {body}", flush=True)
            continue
        if topic:
            try:
                send_ntfy(body, topic, os.environ.get("NTFY_SERVER"), os.environ.get("NTFY_TOKEN"))
                print(f"Sent via ntfy: {body}", flush=True)
                continue
            except (urllib.error.URLError, OSError) as e:
                if not puresms_configured():
                    raise
                print(f"ntfy failed ({e}), sending through PureSMS instead.", file=sys.stderr, flush=True)
        send_puresms(body)
        print(f"Sent SMS: {body}", flush=True)


def after_shabbat(lines, label, dry_run):
    """First check after Shabbat or Yom Tov: one text listing any lines still disrupted."""
    current = basildon_line_only(add_nr_explanations(apply_c2c_website(fetch_statuses(lines, os.environ.get("TFL_APP_KEY")), {})))
    add_live_trains(current)
    problems = [format_still_disrupted(s) for s in current.values() if not s["ok"]]
    print(f"After {label}: " + ("; ".join(problems) or "all lines Good Service"), flush=True)
    if problems:
        send_all([" ".join(problems)], dry_run)
    return drop_live_trains(current)


RECOVER_MINUTES = 15  # Good Service must last this long before "back to Good Service" is sent


def hold_recoveries(previous, current, now=None):
    """A disrupted line reading Good Service again stays disrupted until that has lasted
    RECOVER_MINUTES, so a brief blip (e.g. a source not loading) doesn't send a false
    all-clear followed by a second alert."""
    now = now or datetime.now(UK)
    for line_id, status in current.items():
        before = previous.get(line_id)
        if line_id.startswith("_") or not before or before.get("ok", True) or not status["ok"]:
            continue
        good_since = before.get("good_since") or now.isoformat()
        if now - datetime.fromisoformat(good_since) < timedelta(minutes=RECOVER_MINUTES):
            current[line_id] = {**before, "good_since": good_since,
                                **({"fetched": status["fetched"]} if "fetched" in status else {})}
    return current


def check_once(lines, previous, dry_run):
    """Check the lines, text any changes, and return the state to keep."""
    tfl = fetch_statuses(lines, os.environ.get("TFL_APP_KEY"))
    tfl_c2c_bad = "c2c" in tfl and not tfl["c2c"]["ok"]
    current = hold_recoveries(previous, our_stretch_only(basildon_line_only(
        add_nr_explanations(apply_c2c_website(tfl, previous)))))
    messages = build_messages(previous, current)
    if messages:
        # Only look at the live boards when we are about to send a text.
        messages = build_messages(previous, add_live_trains(current, previous))
    stamp = datetime.now(UK).strftime("%H:%M")
    print(f"{stamp} " + "; ".join(f"{s['name']}: {s['summary']}" for s in current.values()), flush=True)
    if messages:
        send_all(messages, dry_run)
    drop_live_trains(current)
    board_messages, current["_boards"] = watch_boards(previous.get("_boards"), current)
    if board_messages:
        send_all(board_messages, dry_run)
    current["_episode"] = track_sources(previous.get("_episode"), current, tfl_c2c_bad)
    return current


def count_text(n, word):
    return f"{n} train{'s' if n != 1 else ''} {word}"


def format_board_alert(status, line_id, found):
    counts = []
    if found["cancelled"]:
        counts.append(count_text(len(found["cancelled"]), "cancelled"))
    if found["late"]:
        counts.append(count_text(found["late"], "delayed"))
    return (f"{status['name']}: {' and '.join(counts)}. This is most likely a temporary issue or a "
            f"developing disruption as {ANNOUNCER.get(line_id, line_id)} haven't reported it yet. " + BOARDS_INTRO + found["text"])


def watch_boards(state, current, now=None):
    """Alert when the departure boards show problems that nobody has announced: two trains
    cancelled at the last minute or late, in any mix, in the next hour. Only for lines officially
    running normally; an official disruption takes over. No text when the boards clear up; after
    BOARD_CLEAR_MINUTES clear the next problem is a new alert. Returns (messages, state to keep)."""
    now = now or datetime.now(UK)
    state = dict(state or {})
    messages = []
    for line_id, status in current.items():
        if line_id.startswith("_") or line_id not in live_trains.BOARDS:
            continue
        was = state.get(line_id) or {}
        if not status["ok"]:
            state[line_id] = {"trains": was.get("trains", {})}  # the official alerts cover it now
            continue
        found, trains_seen = live_trains.board_problems(line_id, now, os.environ.get("TFL_APP_KEY"),
                                                        was.get("trains"))
        if found is None:
            continue  # boards unreadable: keep what we had
        if found["alert"]:
            reported = set(was.get("cancelled", []))
            if not was.get("alert"):  # one text per board alert; no updates after it
                messages.append(format_board_alert(status, line_id, found) + " " + FOR_UPDATES)
            state[line_id] = {"alert": True, "cancelled": sorted(reported | set(found["cancelled"])),
                              "clear_since": None, "trains": trains_seen}
        elif was.get("alert"):
            clear_since = was.get("clear_since") or now.isoformat()
            if now - datetime.fromisoformat(clear_since) >= timedelta(minutes=BOARD_CLEAR_MINUTES):
                state[line_id] = {"trains": trains_seen}
            else:
                state[line_id] = {**was, "clear_since": clear_since, "trains": trains_seen}
        else:
            state[line_id] = {"trains": trains_seen}
    return messages, state


def track_sources(episode, current, tfl_c2c_bad, now=None):
    """Log which source reported each c2c disruption first. Never breaks the checks."""
    try:
        now = now or datetime.now(UK)
        c2c = current.get("c2c") or {}
        c2c_bad = c2c.get("source") == "c2c" and not c2c.get("ok", True)
        nr_active = []
        if nr_incidents.configured():
            try:
                nr_active = nr_incidents.active_unplanned(
                    nr_incidents.for_operator(nr_incidents.get(), NR_OPERATORS["c2c"]), now)
            except Exception:
                pass
        title = (c2c.get("reasons") or [""])[0].split(":")[0] if c2c_bad else ""
        episode, row = timing.update(episode, now, c2c_bad, title, tfl_c2c_bad, nr_active)
        if row:
            timing.append(row, os.environ.get("DISRUPTION_LOG", "disruption_log.csv"))
            print(f"Logged disruption: first reported by {row['first']} "
                  f"(c2c {row['c2c_website'] or '-'}, TfL {row['tfl'] or '-'}, "
                  f"National Rail {row['national_rail'] or '-'})", flush=True)
        return episode
    except Exception as e:
        print(f"Source tracking failed: {e}", file=sys.stderr, flush=True)
        return episode

# ---------------------------------------------------------------- the phone: settings and text-back

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasker", "settings.json")
SETTINGS_RESEND_HOURS = 24
ASK_POLL_SECONDS = 10


def push_settings(state, dry_run, now=None):
    """Send tasker/settings.json to the phone as "SETTINGS {...}" when it has changed, and once a
    day in case the phone missed it. Tasker keeps the last copy, so Textcliff works offline."""
    now = now or datetime.now(UK)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.dumps(json.load(f), ensure_ascii=False, separators=(",", ":"))
    except (OSError, ValueError) as e:
        print(f"Tasker settings not sent: {e}", file=sys.stderr, flush=True)
        return
    last = state.get("_settings") or {}
    sent_at = last.get("at")
    if last.get("text") == settings and sent_at and \
            now - datetime.fromisoformat(sent_at) < timedelta(hours=SETTINGS_RESEND_HOURS):
        return
    send_phone("SETTINGS " + settings, dry_run)
    state["_settings"] = {"text": settings, "at": now.isoformat()}


def send_phone(body, dry_run):
    """A message for Tasker itself (settings or a text-back reply), not a Traincliff alert."""
    topic = os.environ.get("NTFY_TOPIC")
    if dry_run or not topic:
        print(f"[{'DRY RUN' if dry_run else 'NO NTFY TOPIC'}] to the phone: {body}", flush=True)
        return
    send_ntfy(body, topic, os.environ.get("NTFY_SERVER"), os.environ.get("NTFY_TOKEN"))
    print(f"Sent to the phone: {body[:60]}", flush=True)


def status_reply(lines):
    current = add_live_trains(basildon_line_only(add_nr_explanations(
        apply_c2c_website(fetch_statuses(lines, os.environ.get("TFL_APP_KEY")), {}))), every_line=True)
    return "\n".join(status_lines(v) for v in current.values())  # the full details


def with_name(reply):
    """"Traincliff: " before an answer; the status answer starts on the next line."""
    return "Traincliff:" + ("\n" if reply.startswith(("c2c:", "Suffragette:")) else " ") + reply


def status_lines(status):
    """A line's status for the text-back answer, each direction's trains on its own line:
        c2c: Good Service.
        WCF to BKG:
        11:22 on time, 11:38 on time, 11:52 on time.
        BKG to WCF:
        11:33 on time, 11:48 on time, 12:03 on time."""
    head = f"{status['name']}: {status['summary']}."
    if shown_reasons(status):
        head += " " + " ".join(shown_reasons(status))
    live = (status.get("live") or "").replace(BOARDS_INTRO, "").strip()
    # "WCF to BKG: ... BKG to WCF: ..." -> one line per direction
    boards = [b.strip() for b in re.split(r"\s(?=[A-Z]{3} to [A-Z]{3}:)", live) if b.strip()]
    # "WCF to BKG:" on its own line, the trains on the next
    boards = [re.sub(r"^([A-Z]{3} to [A-Z]{3}:)\s*", "\\1\n", b) for b in boards]
    return "\n".join([head] + boards)


FOLLOW_UP_MINUTES = 20
EARLIER_MINUTES = 90  # "earlier" looks for journeys in the 90 minutes before the first one given  # the same request again within this time gives the journeys after


def _same_request(text):
    return " ".join(re.sub(r"[^a-z0-9:/ ]", " ", text.lower()).split())


def reply_to(text, lines, now=None, memory=None, sender=None):
    """The answer to a text that started with "Traincliff". `memory` keeps, per sender code,
    the last journeys given, so asking the same again (or "Traincliff more") gives the ones after."""
    now = now or datetime.now(UK)
    memory = memory if memory is not None else {}
    request = textback.parse(text, now)
    last = memory.get(sender) if sender else None
    if last and now - datetime.fromisoformat(last["at"]) > timedelta(minutes=FOLLOW_UP_MINUTES):
        last = None
    starts, ends, asked = {}, {}, _same_request(text)
    if request[0] == "earlier" and not last:
        return "Text Traincliff with a journey first (e.g. Traincliff WCF 7:30), then Traincliff earlier."
    if request[0] in ("more", "earlier"):
        if last:
            asked = last["text"]  # keep what was first asked, e.g. "next" means 1 train
            if request[0] == "earlier":
                ends = dict(last.get("first") or {})
            else:
                starts = dict(last["after"])
            request = ("journey", [tuple(p) for p in last["pairs"]], now)
        else:
            request = textback.parse("next", now)
    elif request[0] == "journey" and last and last["text"] == asked:
        starts = dict(last["after"])
    if request[0] == "status":
        return status_reply(lines)
    if request[0] == "journey":
        _, pairs, when = request
        key = os.environ.get("TFL_APP_KEY")
        # "next" means just the next train; otherwise JOURNEYS (2) each way.
        just_next = r"\bnext\b(?!\s+(week|mon|tue|wed|thu|fri|sat|sun))"  # not "next week" / "next tuesday"
        if re.search(just_next, asked, re.I):
            count = 1
        else:
            count = textback.JOURNEYS
        replies, after, first = [], {}, {}
        fetch = lambda a, b, w: textback.fetch_journeys(a, b, w, key)
        for frm, to in pairs:
            start = when
            if f"{frm}>{to}" in starts:  # a follow-up: from just after the last journey given
                start = datetime.fromisoformat(starts[f"{frm}>{to}"]) + timedelta(minutes=1)
            if f"{frm}>{to}" in ends:  # "earlier": the journeys just before the first one given
                end = datetime.fromisoformat(ends[f"{frm}>{to}"])
                start = end - timedelta(minutes=EARLIER_MINUTES)
                found = [j for j in textback.plan_journeys(frm, to, start, fetch, count + 4)
                         if textback._dt(j["startDateTime"]) < end]
                data = {"journeys": found[-count:]}
            else:
                data = {"journeys": textback.plan_journeys(frm, to, start, fetch, count)}
            live = {}
            if os.environ.get("NR_LDB_KEY"):
                live = textback.live_legs(data["journeys"], now,
                                          lambda a, b, w: live_trains.fetch_national_rail(a, b, w))
            replies.append(textback.journey_reply(frm, to, start, data, live, len(data["journeys"]), now))
            if data["journeys"]:
                after[f"{frm}>{to}"] = textback._dt(data["journeys"][-1]["startDateTime"]).isoformat()
                first[f"{frm}>{to}"] = textback._dt(data["journeys"][0]["startDateTime"]).isoformat()
            elif last:  # nothing found: keep where we were, so "more" / "earlier" still work
                for key_, store in (("after", after), ("first", first)):
                    if f"{frm}>{to}" in (last.get(key_) or {}):
                        store[f"{frm}>{to}"] = last[key_][f"{frm}>{to}"]
        if sender:
            memory[sender] = {"text": asked, "pairs": [list(p) for p in pairs],
                              "after": after, "first": first, "at": now.isoformat()}
        return "\n\n".join(replies)  # a blank line between the two directions
    if request[0] == "help":
        return textback.HELP
    return "Sorry, I didn't understand that. " + textback.HELP


def log_request(sender, text, reply, now=None):
    """One line in the checker's log per text-back question, for the weekly review of how people
    use it: a short tag per sender (not the number or the phone's code), what they texted
    (long numbers masked), how it was read, and the start of the answer."""
    now = now or datetime.now(UK)
    tag = hashlib.sha256((sender or "?").encode()).hexdigest()[:4]
    try:
        kind = textback.parse(text, now)[0]
    except Exception:
        kind = "?"
    if reply.startswith("Sorry"):
        kind = "sorry" if "couldn't be read" in reply else "not understood"
    asked = re.sub(r"\d{7,}", "<NUM>", " ".join(text.split()))[:160]
    first = " ".join(reply.split())[:80]
    print(f"Text-back log: [{tag}] {asked!r} -> {kind}, {len(reply)} chars: {first!r}", flush=True)


def answer_requests(state, lines, dry_run, now=None, answer=True):
    """Reply to the "ASK" messages the phone has posted since the last look. With answer=False
    (e.g. over Shabbat) they are only marked as seen. Never raises."""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    now = now or datetime.now(UK)
    try:
        messages = textback.poll(topic, state.get("_ask_since") or "10m",
                                 os.environ.get("NTFY_SERVER") or NTFY_SERVER, os.environ.get("NTFY_TOKEN"))
    except Exception as e:
        print(f"Couldn't read requests from ntfy: {e}", file=sys.stderr, flush=True)
        return
    # Read on from the newest message's time, not its id: ntfy files a delayed message (the
    # CHECKs booked 50 minutes ahead) when it was booked, so "since <its id>" returned the
    # last 50 minutes again on every read. Messages from the last second or so are read
    # again, so the ids already seen are skipped.
    seen = state.get("_ask_seen") or []
    messages = [m for m in messages if m.get("id") not in seen]
    if messages:
        times = [m["time"] for m in messages if isinstance(m.get("time"), int)]
        if times:
            state["_ask_since"] = str(max(times) - 1)  # in case ntfy reads "since" as after it
        else:
            state["_ask_since"] = messages[-1]["id"]
        state["_ask_seen"] = (seen + [m.get("id") for m in messages])[-100:]
    memory = state.setdefault("_asks", {})
    for sender, last in list(memory.items()):
        if now - datetime.fromisoformat(last["at"]) > timedelta(hours=2):
            del memory[sender]
    for m in messages:
        note = m.get("message") or ""
        if note.startswith("NOTE phone script error:"):
            print("Phone script error: " + re.sub(r"\d{7,}", "<NUM>", note[len("NOTE phone script error:"):].strip())[:200],
                  file=sys.stderr, flush=True)
        elif note.startswith("NOTE "):
            print("Text-back log: someone not in the Traincliff label texted Traincliff.", flush=True)
    answered = state.setdefault("_answered", [])
    for request_id, sender, text in textback.requests_in(messages, now):
        # The phone resends a request it couldn't confirm; answer each request number once.
        if request_id in answered:
            print(f"Request {request_id} already answered (sent again by the phone).", flush=True)
            continue
        answered.append(request_id)
        del answered[:-50]
        if not answer:
            print(f"Request {request_id} not answered (Shabbat).", flush=True)
            continue
        try:
            reply = reply_to(text, lines, now, memory, sender)
        except Exception as e:
            print(f"Request {request_id} failed: {e}", file=sys.stderr, flush=True)
            reply = "Sorry, the train information couldn't be read just now. Please try again in a few minutes."
        log_request(sender, text, reply, now)
        try:
            send_phone(f"REPLY {request_id} " + plain_text(with_name(reply)), dry_run)
        except (urllib.error.URLError, OSError) as e:
            print(f"Reply {request_id} not sent: {e}", file=sys.stderr, flush=True)



# Alerts pause at night only once the last trains have gone on all four boards (WCF and BKG
# on c2c, STO and BKG on the Suffragette line), until the end of QUIET_HOURS.
LAST_TRAIN_BEFORE = (4, 30)  # trains before this time still count as tonight's
NIGHT_PAUSE_BY = (2, 0)      # if the boards can't be read, pause from this time anyway


def last_trains_gone(now, read=None):
    """True once every board reads with no train left tonight. False if a board can't be read."""
    read = read or (lambda line: live_trains.read_boards(line, now, os.environ.get("TFL_APP_KEY"), count=None))
    cutoff = now.replace(hour=LAST_TRAIN_BEFORE[0], minute=LAST_TRAIN_BEFORE[1], second=0, microsecond=0)
    for line in ("c2c", "suffragette"):
        for _board, trains in read(line):
            if trains is None:
                return False
            if any(scheduled < cutoff for scheduled, _delay in trains):
                return False
    return True


def night_paused(state, now, read=None):
    """In QUIET_HOURS: whether alerts are paused yet. They pause once the last trains have gone
    (or from NIGHT_PAUSE_BY if the boards can't be read), and stay paused until the morning."""
    today = now.date().isoformat()
    if state.get("_night_off") == today:
        return True
    late = (now.hour, now.minute) >= NIGHT_PAUSE_BY
    try:
        gone = late or last_trains_gone(now, read)
    except Exception as e:
        print(f"Night pause: boards not read: {e}", flush=True)
        gone = False
    if gone:
        state["_night_off"] = today
        print("Last trains gone" + (" (or boards not read)" if late else "") + ", alerts paused until the morning.",
              flush=True)
    return gone


# The phone texts the "Traincliff Admin" label if the checker stops: every PING_MINUTES it posts
# "PING <time>" to ntfy, and a "CHECK <time>" that ntfy holds back and delivers CHECK_MINUTES
# later. When a CHECK arrives and no PING has come since its time, the checker has stopped.
# No CHECK is delivered over Shabbat / Yom Tov or at night (NO_DOWN_TEXT); one is booked for
# just after instead.
PING_MINUTES = 15
CHECK_MINUTES = 50
NO_DOWN_TEXT = ("00:00", "06:30")


def down_text_blocked(when, rest_at=None):
    rest_at = rest_at or (lambda t: shabbat.in_rest_period(t))
    start, end = (datetime.strptime(t, "%H:%M").time() for t in NO_DOWN_TEXT)
    return bool(rest_at(when)) or start <= when.astimezone(UK).time() < end


def heartbeat_checks(now, rest_at=None):
    """[(deliver_at, since)] CHECKs to book now: the regular one, or, if that would arrive in a
    blocked time, one for 60 minutes after that time ends, asking for a PING 5 minutes after it."""
    deliver = now + timedelta(minutes=CHECK_MINUTES)
    if not down_text_blocked(deliver, rest_at):
        return [(deliver, now)]
    end = deliver
    for _ in range(3 * 24 * 12):  # find the end of the blocked time, in 5-minute steps, up to 3 days
        if not down_text_blocked(end, rest_at):
            break
        end += timedelta(minutes=5)
    end = end.replace(second=0, microsecond=0)
    return [(end + timedelta(minutes=60), end + timedelta(minutes=5))]


def heartbeat(state, now, dry_run, rest=None, send=None):
    """Every PING_MINUTES: PING (not over Shabbat / Yom Tov) and book a CHECK. Never raises."""
    last = state.get("_ping")
    if last and now - datetime.fromisoformat(last) < timedelta(minutes=PING_MINUTES):
        return
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    send = send or (lambda body, headers: send_ntfy(body, topic, os.environ.get("NTFY_SERVER"),
                                                   os.environ.get("NTFY_TOKEN"), headers))
    quiet = {"X-Priority": "1", "X-Tags": "heartbeat"}
    try:
        if not rest:
            body = f"PING {int(now.timestamp())}"
            print(f"Heartbeat: {body}", flush=True) if dry_run else send(body, quiet)
        booked = state.get("_checks_booked") or []
        for deliver, since in heartbeat_checks(now):
            key = int(deliver.timestamp())
            if key in booked:
                continue
            body = f"CHECK {int(since.timestamp())}"
            if dry_run:
                print(f"Heartbeat: {body} at {deliver.astimezone(UK):%a %H:%M}", flush=True)
            else:
                send(body, {**quiet, "X-At": str(key)})
            booked = (booked + [key])[-20:]
        state["_checks_booked"] = booked
        state["_ping"] = now.isoformat()
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"Heartbeat not sent, will retry: {e}", file=sys.stderr, flush=True)


def main():
    lines = [l.strip() for l in os.environ.get("TRAIN_LINES", "c2c,suffragette").split(",") if l.strip()]
    state_file = os.environ.get("STATE_FILE", "state.json")
    dry_run = os.environ.get("DRY_RUN") == "1"
    run_minutes = float(os.environ.get("RUN_MINUTES") or 0)
    interval = float(os.environ.get("CHECK_SECONDS") or 60)
    quiet = os.environ.get("QUIET_HOURS", "00:00-05:00")
    morning_at = os.environ.get("MORNING_REMINDER", "06:30")

    if os.environ.get("WEEKLY_PREVIEW") == "1":
        send_weekly(lines, coming_weekend(datetime.now(UK)), dry_run)
        return 0

    if os.environ.get("TEST_BOARDS") == "1":
        # What the board alert would say right now for each line, whatever its official status.
        texts = []
        for line_id in lines:
            found, _ = live_trains.board_problems(line_id, app_key=os.environ.get("TFL_APP_KEY"))
            name = "c2c" if line_id == "c2c" else line_id.capitalize()
            if found is None:
                texts.append(f"{name}: boards could not be read.")
            elif found["alert"]:
                texts.append(format_board_alert({"name": name}, line_id, found))
            else:
                texts.append(f"{name}: no board problems in the next hour.")
        send_all(["TEST. " + " ".join(texts)], dry_run)
        return 0

    if os.environ.get("TEST_AFTER_SHABBAT") == "1":
        current = add_live_trains(basildon_line_only(add_nr_explanations(
            apply_c2c_website(fetch_statuses(lines, os.environ.get("TFL_APP_KEY")), {}))))
        problems = [format_still_disrupted(s) for s in current.values() if not s["ok"]]
        if not problems:
            problems = ["c2c: Severe Delays since Sat 14:32. Signal failure at Upminster. "
                        "Still disrupted. (example)"]
        send_all(["TEST. " + " ".join(problems)], dry_run)
        return 0

    if os.environ.get("SEND_SETTINGS") == "1":
        # Send the Tasker settings now, e.g. right after importing a new Tasker project.
        push_settings({}, dry_run)
        return 0

    if os.environ.get("TEST_ASK"):
        # What the phone would text back to someone who sent this. Several texts separated by
        # "|" are a conversation from one person, e.g. "Traincliff WCF 7:30 | Traincliff earlier".
        memory = {}
        for ask in [a.strip() for a in os.environ["TEST_ASK"].split("|") if a.strip()]:
            print(f"Text: {ask}", flush=True)
            print("Text-back reply: " + plain_text(with_name(reply_to(ask, lines, memory=memory,
                                                                             sender="u0"))), flush=True)
        return 0

    if os.environ.get("TEST_SMS") == "1":
        current = add_live_trains(basildon_line_only(add_nr_explanations(
            apply_c2c_website(fetch_statuses(lines, os.environ.get("TFL_APP_KEY")), {}))), every_line=True)
        status = " ".join(format_problem(v) for v in current.values())
        send_all([f"Test message. {status}"], dry_run)
        return 0

    shabbat_on = os.environ.get("SHABBAT", "1") != "0"
    candle_minutes = float(os.environ.get("SHABBAT_CANDLE_MINUTES") or 18)
    end_minutes = float(os.environ.get("SHABBAT_END_MINUTES") or 72)
    margin = float(os.environ.get("SHABBAT_MARGIN_MINUTES") or 5)

    state = load_state(state_file)
    deadline = time.monotonic() + run_minutes * 60
    while True:
        now = datetime.now(UK)
        rest = shabbat_on and shabbat.in_rest_period(now, candle_minutes, end_minutes, margin)
        if not rest:
            try:
                push_settings(state, dry_run, now)
            except (urllib.error.URLError, OSError) as e:
                print(f"Tasker settings not sent, will retry: {e}", file=sys.stderr, flush=True)
        heartbeat(state, now, dry_run, rest)
        if rest:
            print(f"{rest}, not checking.", flush=True)
            if state.get("_after_shabbat") != rest:
                state["_after_shabbat"] = rest
                save_state(state_file, state)
        elif in_quiet_hours(quiet, now) and night_paused(state, now):
            print("Quiet hours, not checking.", flush=True)
        else:
            try:
                if morning_due(now, state.get("_morning"), morning_at):
                    send_morning(state, dry_run)
                    state["_morning"] = now.date().isoformat()
                    save_state(state_file, state)
                if weekly_due(now, state.get("_weekly")):
                    send_weekly(lines, coming_weekend(now), dry_run)
                    state["_weekly"] = now.strftime("%G-W%V")
                    save_state(state_file, state)
                markers = {k: v for k, v in state.items() if k.startswith("_")}
                label = markers.pop("_after_shabbat", None)
                if label:
                    new_state = after_shabbat(lines, label if isinstance(label, str) else "Shabbat", dry_run)
                else:
                    new_state = check_once(lines, state, dry_run)
                state = {**markers, **new_state}
                save_state(state_file, state)
            except (urllib.error.URLError, OSError, ValueError) as e:
                # Keep the old state so a failed SMS is retried on the next check.
                if run_minutes <= 0:
                    raise
                print(f"Check failed, will retry: {e}", file=sys.stderr, flush=True)
        if time.monotonic() + interval >= deadline:
            break
        # Between checks, answer texts sent to the phone within a few seconds.
        wake = time.monotonic() + interval
        while time.monotonic() < wake:
            answer_requests(state, lines, dry_run, answer=not rest)
            save_state(state_file, state)
            time.sleep(max(0.0, min(ASK_POLL_SECONDS, wake - time.monotonic())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
