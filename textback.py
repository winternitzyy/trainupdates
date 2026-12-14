"""Answers texts sent to the Tasker phone that start with "Traincliff".

The phone posts "ASK <id> <their text>" to the ntfy topic; the checker answers
with "REPLY <id> <answer>", and the phone texts the answer to whoever asked.
Phone numbers stay on the phone: only the id goes through ntfy.

What people can text:
  Traincliff                      how both lines are running, with the next trains
  Traincliff status               the same
  Traincliff WCF to STO           the next 3 journeys, with times and platforms
  Traincliff STO to WCF 18:30     journeys leaving from 18:30 today
  Traincliff WCF STO tomorrow 8:15, ... sun 10:00, ... 21/12 07:45
  Traincliff help                 this list
"""

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
USER_AGENT = "trainupdates/1.0 (+https://github.com/winternitzyy/trainupdates)"
JOURNEY_URL = "https://api.tfl.gov.uk/Journey/JourneyResults/{frm}/to/{to}"
MAX_AGE_MINUTES = 10  # older requests (e.g. sent while the checker was restarting) get no reply
JOURNEYS = 3
# Shortest change at Barking we plan for: someone who knows the station makes it even
# when TfL's planner wouldn't. Changes under QUICK_CHANGE minutes are marked in the reply.
MIN_CHANGE = 1
QUICK_CHANGE = 4

# Station code -> (TfL stop id, name used in replies)
STATIONS = {
    "WCF": ("910GWCLIFF", "Westcliff"),
    "BKG": ("910GBARKING", "Barking"),
    "STO": ("910GSTOTNHM", "South Tottenham"),
}
ALIASES = {
    "wcf": "WCF", "westcliff": "WCF", "westcliff-on-sea": "WCF", "westcliff on sea": "WCF",
    "bkg": "BKG", "barking": "BKG",
    "sto": "STO", "south tottenham": "STO", "tottenham": "STO", "s tottenham": "STO",
}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

HELP = ("Text Traincliff to get how c2c and the Suffragette line are running. "
        "For journeys text e.g. Traincliff WCF to STO, or add a time or day: "
        "Traincliff STO to WCF 18:30, Traincliff WCF to STO tomorrow 8:15, "
        "Traincliff WCF to STO sun 10:00. Stations: WCF, BKG, STO.")


# ---------------------------------------------------------------- reading requests

def parse(text, now):
    """("status",), ("help",), ("journey", from, to, when) or ("unknown",) for a text."""
    words = re.sub(r"^\s*traincliff\b[\s:,.-]*", "", text.strip(), flags=re.I).strip().lower()
    words = re.sub(r"[.!?]+$", "", words).strip()
    if words in ("", "status", "update", "now", "live", "trains"):
        return ("status",)
    if words in ("help", "?", "info", "commands"):
        return ("help",)
    found = []  # (position, code)
    for alias in sorted(ALIASES, key=len, reverse=True):
        for m in re.finditer(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", words):
            if not any(s <= m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), ALIASES[alias]))
    found.sort()
    if len(found) < 2 or found[0][2] == found[1][2]:
        return ("unknown",)
    rest = words[found[1][1]:]
    when = parse_when(rest, now)
    if when is None:
        return ("unknown",)
    return ("journey", found[0][2], found[1][2], when)


def parse_when(text, now):
    """The time asked for in `text` ("", "18:30", "tomorrow 8:15", "sun 10:00", "21/12 07:45"),
    or None if it can't be read. No time means now; a day with no time means 06:00."""
    text = text.strip()
    day = now.date()
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)
    if m:
        year = int(m.group(3)) if m.group(3) else now.year
        year += 2000 if year < 100 else 0
        try:
            day = datetime(year, int(m.group(2)), int(m.group(1))).date()
        except ValueError:
            return None
        if not m.group(3) and day < now.date():
            day = day.replace(year=day.year + 1)
        text = text[:m.start()] + text[m.end():]
    elif re.search(r"\btomorrow\b", text):
        day = now.date() + timedelta(days=1)
        text = re.sub(r"\btomorrow\b", "", text)
    else:
        m = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", text)
        if m:
            ahead = (DAYS.index(m.group(1)) - now.weekday()) % 7
            day = now.date() + timedelta(days=ahead)
            text = text[:m.start()] + text[m.end():]
    text = re.sub(r"\b(at|from|on|leaving|today)\b", "", text).strip()
    if not text:
        if day == now.date():
            return now
        return datetime.combine(day, datetime.min.time(), UK).replace(hour=6)
    m = re.fullmatch(r"(\d{1,2})(?:[:.]?(\d{2}))?\s*(am|pm)?", text)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and hour < 12:
        hour += 12
    if m.group(3) == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return datetime.combine(day, datetime.min.time(), UK).replace(hour=hour, minute=minute)


# ---------------------------------------------------------------- journeys

def fetch_journeys(frm, to, when, app_key=None):
    params = {"date": f"{when:%Y%m%d}", "time": f"{when:%H%M}", "timeIs": "Departing",
              "mode": "national-rail,overground", "journeyPreference": "LeastTime"}
    if app_key:
        params["app_key"] = app_key
    url = (JOURNEY_URL.format(frm=STATIONS[frm][0], to=STATIONS[to][0]) + "?"
           + urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def _hm(value):
    try:
        return datetime.fromisoformat(value).strftime("%H:%M")
    except (TypeError, ValueError):
        return "?"


def _name(point):
    return re.sub(r"\s+(Rail|Underground|DLR)?\s*Station$", "", (point or {}).get("commonName") or "?")


def _code(point):
    return next((c for c, (stop, _) in STATIONS.items() if stop == (point or {}).get("naptanId")), None)


def train_legs(journey):
    return [l for l in journey.get("legs") or [] if ((l.get("mode") or {}).get("id") or "") != "walking"]


def leg_via(leg):
    """"via Ockendon" / "via Rainham" for a c2c train that doesn't go via Basildon, else None."""
    stops = " ".join(p.get("name") or "" for p in (leg.get("path") or {}).get("stopPoints") or [])
    if "Basildon" in stops:
        return None
    for place in ("Ockendon", "Rainham"):
        if place in stops:
            return "via " + place
    return None


def journey_via(journey):
    return next((v for v in map(leg_via, train_legs(journey)) if v), None)


def find_journeys(frm, to, when, fetch, count=JOURNEYS, pages=3):
    """The next `count` journeys using the Basildon line. The long trains via Rainham or
    Ockendon are only given when no journey goes via Basildon, e.g. during works.
    `fetch(frm, to, when)` is fetch_journeys; it is asked again from after the last
    journey when long trains crowd out the Basildon ones."""
    main, long, seen = [], [], set()
    for _ in range(pages):
        journeys = (fetch(frm, to, when) or {}).get("journeys") or []
        new = [j for j in journeys if (j.get("startDateTime"), j.get("arrivalDateTime")) not in seen]
        if not new:
            break
        for j in new:
            seen.add((j.get("startDateTime"), j.get("arrivalDateTime")))
            (long if journey_via(j) else main).append(j)
        if len(main) >= count:
            break
        try:
            when = datetime.fromisoformat(new[-1]["startDateTime"]).replace(tzinfo=UK) + timedelta(minutes=1)
        except (KeyError, TypeError, ValueError):
            break
    return (main or long)[:count]


def _dt(value):
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UK)
    except (TypeError, ValueError):
        return None


def _minutes(a, b):
    return int((b - a).total_seconds() // 60)


def plan_journeys(frm, to, when, fetch, count=JOURNEYS):
    """Full journeys between Westcliff and South Tottenham, changing at Barking with as
    little as MIN_CHANGE minutes, which TfL's planner won't plan. Each half is asked for
    separately: the c2c half through find_journeys (Basildon line first), the Suffragette
    half from the time the first train gets to Barking. Journeys to or from Barking itself
    are just find_journeys. Each journey gets "change": minutes at Barking."""
    if "BKG" in (frm, to):
        return find_journeys(frm, to, when, fetch, count)
    plans, start, last_key = {}, when, None
    for _ in range(count + 3):
        firsts = find_journeys(frm, "BKG", start, fetch, count)
        if not firsts:
            break
        for first in firsts:
            arrive = _dt(first.get("arrivalDateTime"))
            if arrive is None:
                continue
            seconds = find_journeys("BKG", to, arrive + timedelta(minutes=MIN_CHANGE), fetch, 1)
            if not seconds:
                continue
            second = seconds[0]
            leave, end = _dt(second.get("startDateTime")), _dt(second.get("arrivalDateTime"))
            begin = _dt(first.get("startDateTime"))
            if None in (leave, end, begin):
                continue
            journey = {"startDateTime": first["startDateTime"], "arrivalDateTime": second["arrivalDateTime"],
                       "duration": _minutes(begin, end), "change": _minutes(arrive, leave),
                       "legs": train_legs(first) + train_legs(second)}
            # Two first trains making the same connection: keep the one that leaves later.
            key = last_key = second["arrivalDateTime"]
            if key not in plans or plans[key]["startDateTime"] < journey["startDateTime"]:
                plans[key] = journey
        # Done once a later first train can only connect into later journeys than ours.
        if len(plans) >= count and last_key and last_key > sorted(plans)[count - 1]:
            break
        last = _dt(firsts[-1].get("startDateTime"))
        if last is None:
            break
        start = last + timedelta(minutes=1)
    return sorted(plans.values(), key=lambda j: j["startDateTime"])[:count]


def describe_journey(journey, live=None):
    """"21:22 to 22:28 (66 min): Westcliff 21:22 platform 2 (on time) to Barking 21:57,
    change to Barking 22:09 platform 7 to South Tottenham 22:28." `live` maps a leg's
    (station code, departure "HH:MM") to its platform and how it is running on the boards."""
    parts = []
    for leg in train_legs(journey):
        dep, arr = leg.get("departurePoint"), leg.get("arrivalPoint")
        when = _hm(leg.get("departureTime"))
        text = f"{_name(dep)} {when}"
        if leg_via(leg):
            text += f" ({leg_via(leg)})"
        info = (live or {}).get((_code(dep), when)) or {}
        if info.get("platform"):
            text += f" platform {info['platform']}"
        if info.get("status"):
            text += f" ({info['status']})"
        parts.append(f"{text} to {_name(arr)} {_hm(leg.get('arrivalTime'))}")
    change = journey.get("change")
    joint = (f", quick change ({change} min) to " if change is not None and change < QUICK_CHANGE
             else ", change to ")
    return (f"{_hm(journey.get('startDateTime'))} to {_hm(journey.get('arrivalDateTime'))} "
            f"({journey.get('duration', '?')} min): " + joint.join(parts) + ".")


def journey_reply(frm, to, when, data, live=None, count=JOURNEYS):
    journeys = (data or {}).get("journeys") or []
    head = f"{STATIONS[frm][1]} to {STATIONS[to][1]}, {when:%a %d %b}"
    if not journeys:
        return head + ": no journeys found."
    return head + ". " + " ".join(f"{i}) {describe_journey(j, live)}"
                                  for i, j in enumerate(journeys[:count], 1))


def live_legs(journeys, now, fetch_board, hours=30, status_hours=2):
    """Platform and running of each train leg, from the National Rail boards, which know
    platforms about a day ahead: {(station code, "HH:MM"): {"platform": "2", "status": "on time"}}.
    How a train is running is only given for trains in the next `status_hours`.
    `fetch_board(from_code, to_code, when)` returns a staff board from `when`; boards that
    fail are skipped."""
    import live_trains
    live, boards = {}, {}
    for journey in journeys:
        for leg in train_legs(journey):
            frm, to = _code(leg.get("departurePoint")), _code(leg.get("arrivalPoint"))
            dep = _dt(leg.get("departureTime"))
            if dep is None or not frm or not to or not now - timedelta(minutes=5) <= dep <= now + timedelta(hours=hours):
                continue
            # A board covers 2 hours from its start time: reuse one that covers this train.
            start = next((t for (f, d, t) in boards if (f, d) == (frm, to) and t <= dep <= t + timedelta(minutes=100)),
                         None)
            if start is None:
                start = max(now, dep - timedelta(minutes=5))
                try:
                    boards[(frm, to, start)] = fetch_board(frm, to, start)
                except Exception as e:
                    print(f"Board {frm} to {to} failed: {e}", flush=True)
                    boards[(frm, to, start)] = None
            for s in (boards[(frm, to, start)] or {}).get("trainServices") or []:
                std = live_trains._time(s.get("std"), UK)
                if std is None or std.strftime("%Y-%m-%d %H:%M") != dep.strftime("%Y-%m-%d %H:%M"):
                    continue
                status = ""
                if dep <= now + timedelta(hours=status_hours):
                    trains = live_trains.next_national_rail_trains({"trainServices": [s]}, now - timedelta(hours=1))
                    status = live_trains.describe_train(*trains[0][:2]).split(" ", 1)[1] if trains else ""
                live[(frm, dep.strftime("%H:%M"))] = {"platform": s.get("platform") or "", "status": status}
    return live


# ---------------------------------------------------------------- ntfy

def poll(topic, since, server="https://ntfy.sh", token=None):
    """Messages on the ntfy topic since `since` (a message id or e.g. "10m"), oldest first."""
    url = f"{server.rstrip('/')}/{urllib.parse.quote(topic)}/json?" + urllib.parse.urlencode(
        {"poll": "1", "since": since})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        events = [json.loads(line) for line in resp.read().decode("utf-8").splitlines() if line.strip()]
    return [e for e in events if e.get("event") == "message"]


def requests_in(messages, now):
    """[(request id, text)] for the "ASK <id> <text>" messages, leaving out old ones."""
    found = []
    for m in messages:
        match = re.match(r"ASK (\d+) (.*)", m.get("message") or "", re.S)
        if not match:
            continue
        sent = datetime.fromtimestamp(m.get("time") or 0, UK)
        if now - sent > timedelta(minutes=MAX_AGE_MINUTES):
            print(f"Skipping old request {match.group(1)} from {sent:%H:%M}", flush=True)
            continue
        found.append((match.group(1), match.group(2).strip()))
    return found
