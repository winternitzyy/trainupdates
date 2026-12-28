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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
USER_AGENT = "trainupdates/1.0 (+https://github.com/winternitzyy/trainupdates)"
JOURNEY_URL = "https://api.tfl.gov.uk/Journey/JourneyResults/{frm}/to/{to}"
MAX_AGE_MINUTES = 10  # older requests (e.g. sent while the checker was restarting) get no reply
JOURNEYS = 2  # trains per direction in an answer without "next"
# Shortest change at Barking we plan for: someone who knows the station makes it even
# when TfL's planner wouldn't. Changes under QUICK_CHANGE minutes are marked in the reply.
MIN_CHANGE = 1
QUICK_CHANGE = 4
TIGHT_CHANGE = 1  # with a change this short, a train with more time to change is given too

# Station code -> (TfL stop id, name used in replies)
STATIONS = {
    "WCF": ("910GWCLIFF", "Westcliff"),
    "BKG": ("910GBARKING", "Barking"),
    "STO": ("910GSTOTNHM", "South Tottenham"),
}
ALIASES = {
    "wcf": "WCF", "westcliff": "WCF", "westcliff-on-sea": "WCF", "westcliff on sea": "WCF",
    "bkg": "BKG", "barking": "BKG",
    "westcliffe": "WCF", "westclif": "WCF", "west cliff": "WCF", "wesrcliff": "WCF", "wc": "WCF",
    "barkin": "BKG", "barkng": "BKG",
    "sto": "STO", "south tottenham": "STO", "tottenham": "STO", "s tottenham": "STO",
    "stop": "STO",  # phones autocorrect "sto" to "stop"
    "south tott": "STO", "s tott": "STO", "tott": "STO", "stotts": "STO", "sth tottenham": "STO",
    "s. tottenham": "STO", "southtottenham": "STO", "south tottanham": "STO",
}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

HELP = ("Text Traincliff for how c2c and the Suffragette line are running. For train times add "
        "stations, a time or a day in any order, e.g. Traincliff WCF to STO, Traincliff next, "
        "Traincliff next WCF, Traincliff to STO, Traincliff 2pm, Traincliff 14:00 tomorrow, "
        "Traincliff STO sunday 10am, Traincliff first train friday, Traincliff in 30 min. "
        "Then Traincliff more or Traincliff earlier for later or earlier trains. "
        "Stations: WCF, BKG, STO.")


# ---------------------------------------------------------------- reading requests

# "Traincliff", and what phones autocorrect it to: Train cliff, Train lift, Trainclif, Traincliffe.
# The same pattern is in scripts/make_tasker.py for the phone.
KEYWORD = r"^\s*train[\s-]*(cliffe?|clif|lift)\b"
# Words that carry no meaning in a request ("Traincliff what's the next train from WCF please").
FILLER = {"next", "train", "trains", "the", "please", "pls", "plz", "thanks", "thx", "from", "to", "going",
          "go", "get", "me", "a", "i", "want", "need", "journey", "journeys", "route", "times", "time", "when",
          "whats", "what", "is", "are", "there", "any", "departures", "leaving", "departing", "for", "and",
          "home", "back", "today", "can", "you", "tell", "give", "send", "my", "of", "s", "on", "at", "after",
          "about", "around", "approx", "by", "it", "us", "one", "ones", "service", "services"}
STATUS_WORDS = {"", "status", "update", "updates", "now", "live", "trains", "line", "lines", "service",
                "how", "hows", "running"}
HELP_WORDS = {"help", "?", "info", "commands", "options", "menu", "how to", "what can i text"}
# Asking for the journeys after the ones just given.
MORE_WORDS = {"more", "later", "again", "next again", "later ones", "more trains", "after that", "then",
              "and then", "next one", "next ones", "the next one", "after", "later trains", "another",
              "others", "other"}
# Asking for the journeys before the ones just given.
EARLIER_WORDS = {"earlier", "before", "earlier ones", "earlier trains", "before that", "earlier one",
                 "previous", "prev", "earlier please", "earlier pls", "back", "go back"}
# Times of day: "tonight", "afternoon"...
PARTS_OF_DAY = {"first": (4, 0), "early": (5, 0), "morning": (6, 0), "noon": (12, 0), "midday": (12, 0),
                "lunchtime": (12, 0), "afternoon": (13, 0), "evening": (17, 0), "tonight": (18, 0),
                "night": (20, 0)}
# From a station alone, where people are going (Barking: both ways).
ONWARD = {"WCF": ["STO"], "STO": ["WCF"], "BKG": ["WCF", "STO"]}


def parse(text, now):
    """What a text asks for: ("status",), ("help",), ("unknown",) or
    ("journey", [(from, to), ...], when). Stations, a time and a day can come in any
    order, with or without "to"/"from", and other words are ignored:
      WCF to STO, sto wcf, to STO, from Barking, next wcf, westcliff 2pm,
      14:00 tomorrow (both ways), next (both ways), first train sunday, tonight..."""
    words = re.sub(KEYWORD + r"[\s:,.-]*", "", text.strip(), flags=re.I).strip().lower()
    words = re.sub(r"\s*(->|→|>|–|—)\s*|\s+-\s+", " to ", words)
    words = re.sub(r"[!?,;'\"()]+", " ", words)
    words = re.sub(r"\.(?!\d)", " ", words)  # keep 18.30
    words = " ".join(words.split())
    if words in HELP_WORDS or "help" in words.split():
        return ("help",)
    if words in MORE_WORDS:
        return ("more",)
    if words in EARLIER_WORDS:
        return ("earlier",)
    if words in STATUS_WORDS or set(words.split()) <= STATUS_WORDS | {"the", "is", "are", "please", "pls"}:
        return ("status",)

    found = []  # (start, end, code, "to" / "from" / None)
    for alias in sorted(ALIASES, key=len, reverse=True):
        for m in re.finditer(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", words):
            if not any(st <= m.start() < en for st, en, _, _ in found):
                before = words[:m.start()].split()
                mark = before[-1] if before and before[-1] in ("to", "from") else None
                found.append((m.start(), m.end(), ALIASES[alias], mark))
    found.sort()
    rest = words
    for st, en, _, _ in sorted(found, reverse=True):
        rest = rest[:st] + " " + rest[en:]

    # "next week", "next week tuesday", "next tuesday": a day in next week (Monday to Sunday).
    rest = re.sub(r"\bnext\s+week\b", " nextweek ", rest)
    rest = re.sub(r"\bnext\s+(?=(mon|tue|wed|thu|fri|sat|sun))", " nextweek ", rest)
    rest = re.sub(r"\bweek\s+(?=(mon|tue|wed|thu|fri|sat|sun))", " ", rest)
    when = parse_when(" ".join(w for w in rest.split() if w not in FILLER), now)
    if when is None:
        return ("unknown",)

    codes = [(code, mark) for _, _, code, mark in found]
    if len(codes) > 2 or (len(codes) == 2 and codes[0][0] == codes[1][0]):
        return ("unknown",)
    if len(codes) == 2:
        (a, mark_a), (b, mark_b) = codes
        pairs = [(b, a)] if mark_a == "to" or mark_b == "from" else [(a, b)]
    elif len(codes) == 1:
        code, mark = codes[0]
        if mark == "to":
            pairs = [(other, code) for other in ONWARD[code]]
        else:
            pairs = [(code, other) for other in ONWARD[code]]
    else:
        pairs = [("WCF", "STO"), ("STO", "WCF")]
    if len(pairs) == 2:
        # Both ways: the way people usually go at that time first. Mornings towards
        # South Tottenham, from 14:00 back towards Westcliff.
        first = "STO" if when.hour < 14 else "WCF"
        pairs.sort(key=lambda p: p[1] != first)
    return ("journey", pairs, when)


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
        next_week = re.search(r"\bnextweek\b", text)
        text = re.sub(r"\bnextweek\b", "", text)
        m = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", text)
        if next_week:
            monday = now.date() + timedelta(days=7 - now.weekday())
            day = monday + timedelta(days=DAYS.index(m.group(1)) if m else 0)
        elif m:
            ahead = (DAYS.index(m.group(1)) - now.weekday()) % 7
            day = now.date() + timedelta(days=ahead)
        if m:
            text = text[:m.start()] + text[m.end():]
    text = re.sub(r"\b(at|from|on|leaving|today)\b", "", text).strip()
    named_day = day != now.date()
    text = re.sub(r"^in\s+(?!\d|an?\b|half\b)", "", text).strip()  # "in the morning"
    m = re.fullmatch(r"in\s+(\d+|an|a|half an)\s*(min|mins|minutes|m|hour|hours|hr|hrs|h)", text)
    if m:
        n = {"an": 1, "a": 1, "half an": 0.5}.get(m.group(1)) or int(m.group(1))
        return now + timedelta(minutes=n * (60 if m.group(2).startswith("h") else 1))
    for part, (h, mi) in PARTS_OF_DAY.items():
        if re.fullmatch(rf"(this\s+)?{part}", text):
            when = datetime.combine(day, datetime.min.time(), UK).replace(hour=h, minute=mi)
            if not named_day and when < now:
                # "tonight" at 21:00 means now; "morning" at 21:00 means tomorrow morning.
                return now if part in ("evening", "tonight", "night") else when + timedelta(days=1)
            return when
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
    when = datetime.combine(day, datetime.min.time(), UK).replace(hour=hour, minute=minute)
    if not named_day and when < now - timedelta(hours=1):
        when += timedelta(days=1)  # "8:00" texted in the evening means tomorrow morning
    return when


# ---------------------------------------------------------------- journeys

def fetch_journeys(frm, to, when, app_key=None):
    params = {"date": f"{when:%Y%m%d}", "time": f"{when:%H%M}", "timeIs": "Departing",
              "mode": "national-rail,overground,replacement-bus", "journeyPreference": "LeastTime"}
    if app_key:
        params["app_key"] = app_key
    url = (JOURNEY_URL.format(frm=STATIONS[frm][0], to=STATIONS[to][0]) + "?"
           + urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # TfL's planner found no journey (e.g. no trains that late): not a fault
            print(f"Journey planner: no journeys {frm} to {to} at {when:%a %H:%M}", flush=True)
            return {"journeys": []}
        raise


def _hm(value):
    try:
        return datetime.fromisoformat(value).strftime("%H:%M")
    except (TypeError, ValueError):
        return "?"


def _name(point):
    return re.sub(r"\s+(Rail|Underground|DLR)?\s*Station$", "", (point or {}).get("commonName") or "?")


# National Rail codes of the other stations our journeys can use, for their departure boards.
CRS = {"Southend Central": "SOC", "Southend East": "SOE", "Shoeburyness": "SRY", "Thorpe Bay": "TPB",
       "Chalkwell": "CHW", "Leigh-on-Sea": "LES", "Benfleet": "BEF", "Pitsea": "PSE", "Basildon": "BSO",
       "Laindon": "LAI", "West Horndon": "WHO", "Upminster": "UPM", "Stanford-le-Hope": "SFO",
       "East Tilbury": "ETL", "Tilbury Town": "TIL", "Grays": "GRY", "Chafford Hundred": "CFH",
       "Ockendon": "OCK", "Purfleet": "PFL", "Rainham (Essex)": "RNM", "Rainham": "RNM",
       "Dagenham Dock": "DDK", "West Ham": "WEH", "Limehouse": "LHS", "London Fenchurch Street": "FST"}


def _crs(point):
    """The National Rail code of a station: ours, or one of CRS."""
    return _code(point) or CRS.get(_name(point))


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


def _is_bus(leg):
    return "bus" in ((leg.get("mode") or {}).get("id") or "")


def _faster_options(journeys):
    """Drop journeys that another one beats: leaving no earlier and arriving no later
    (a direct train wins a tie)."""
    kept = []
    for j in journeys:
        start, end = j.get("startDateTime") or "", j.get("arrivalDateTime") or ""
        beaten = any(o is not j and (o.get("startDateTime") or "") >= start
                     and (o.get("arrivalDateTime") or "") <= end
                     and ((o.get("startDateTime") or "") > start or (o.get("arrivalDateTime") or "") < end
                          or len(train_legs(o)) < len(train_legs(j)))
                     for o in journeys)
        if not beaten:
            kept.append(j)
    return sorted(kept, key=lambda j: j.get("startDateTime") or "")


def find_journeys(frm, to, when, fetch, count=JOURNEYS, pages=3):
    """The next `count` journeys for one half of the trip (to or from Barking), best first:
    - direct trains via Basildon, plus journeys with a change on the way when they get
      there sooner (e.g. a fast train that doesn't stop at Barking, then a stopping one);
    - only if no direct train goes via Basildon: the direct long trains via Rainham or
      Ockendon (and quicker journeys with a change);
    - only if there is no direct train at all (e.g. engineering works): journeys with
      a change, or with a replacement bus.
    `fetch(frm, to, when)` is fetch_journeys; it is asked again from after the last
    journey when other journeys crowd out the direct Basildon ones."""
    main, long, changes, buses, seen = [], [], [], [], set()
    for _ in range(pages):
        journeys = (fetch(frm, to, when) or {}).get("journeys") or []
        new = [j for j in journeys if (j.get("startDateTime"), j.get("arrivalDateTime")) not in seen]
        if not new:
            break
        for j in new:
            seen.add((j.get("startDateTime"), j.get("arrivalDateTime")))
            legs = train_legs(j)
            if any(_is_bus(l) for l in legs):
                buses.append(j)
            elif len(legs) > 1:
                changes.append(j)
            else:
                (long if journey_via(j) else main).append(j)
        if len(main) >= count:
            break
        try:
            when = datetime.fromisoformat(new[-1]["startDateTime"]).replace(tzinfo=UK) + timedelta(minutes=1)
        except (KeyError, TypeError, ValueError):
            break
    direct = main or long
    if direct:
        # A change only counts if it beats the direct trains, so up to the last direct one.
        last = max(j.get("startDateTime") or "" for j in direct)
        options = _faster_options(direct + [j for j in changes if (j.get("startDateTime") or "") <= last])
    else:
        options = _faster_options(changes) or _faster_options(buses)
    return options[:count]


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
    plans, others, start, last_key = {}, {}, when, None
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
            others.setdefault(key, []).append(journey)
        # Done once a later first train can only connect into later journeys than ours.
        if len(plans) >= count and last_key and last_key > sorted(plans)[count - 1]:
            break
        last = _dt(firsts[-1].get("startDateTime"))
        if last is None:
            break
        start = last + timedelta(minutes=1)
    chosen = sorted(plans.values(), key=lambda j: j["startDateTime"])[:count]
    # A change of TIGHT_CHANGE minutes is easy to miss: also give the latest earlier train
    # making the same connection with more time at Barking (it doesn't count in `count`).
    extra = []
    for j in chosen:
        if j["change"] <= TIGHT_CHANGE:
            safer = [o for o in others.get(j["arrivalDateTime"], []) if o["change"] > TIGHT_CHANGE]
            if safer:
                extra.append(max(safer, key=lambda o: o["startDateTime"]))
    return sorted(chosen + extra, key=lambda j: j["startDateTime"])


def _short_status(status):
    """"on time" -> "OT", "3 minutes delayed" -> "+3m", "cancelled" -> "CANC", "delayed" -> "late"."""
    m = re.match(r"(\d+) minutes? delayed", status or "")
    if m:
        return f"+{m.group(1)}m"
    return {"on time": "OT", "cancelled": "CANC", "delayed": "late"}.get(status, status)


def describe_journey(journey, live=None):
    """One line for the journey, then one line per train (the from station is at the start of
    the answer, so it isn't repeated):
        21:22-22:28 (1h 06m)
        21:22 Plat.2 +3m > BKG 21:57
        22:09 Plat.7 OT > STO 22:28
    Short, for a text: station codes, the change at Barking as arrive/leave times, and how
    trains are running as OT (on time), +3m, late or CANC. `live` maps a leg's
    (station code, departure "HH:MM") to its platform and how it is running on the boards."""
    legs = train_legs(journey)
    text = ""
    for n, leg in enumerate(legs):
        dep = leg.get("departurePoint")
        when = _hm(leg.get("departureTime"))
        text += when if n == 0 else f"\n{when}"  # each train on its own line
        if n > 0 and _code(dep) == "BKG" and journey.get("change") is not None \
                and journey["change"] < QUICK_CHANGE:
            text += f" ({journey['change']}m)"
        if leg_via(leg):
            text += f" {leg_via(leg)}"
        if _is_bus(leg):
            text += " BUS"  # rail replacement bus
        info = (live or {}).get((_crs(dep), when)) or {}
        if info.get("platform"):
            text += f" Plat.{info['platform']}"
        if info.get("status"):
            text += f" {_short_status(info['status'])}"
        arr = leg.get("arrivalPoint")
        text += f" > {_code(arr) or _name(arr)} {_hm(leg.get('arrivalTime'))}"
    return (f"{_hm(journey.get('startDateTime'))}-{_hm(journey.get('arrivalDateTime'))} "
            f"({_duration(journey.get('duration'))})\n{text}")


def _day(start, now):
    """"" for today, "Tue" within the week, "Tue 22/12" further ahead."""
    if start is None or start.date() == now.date():
        return ""
    if (start.date() - now.date()).days < 7:
        return f"{start:%a}"
    return f"{start:%a %d/%m}"


def journey_reply(frm, to, when, data, live=None, count=JOURNEYS, now=None):
    """The text for one direction, e.g. "STO>WCF Tue 1) 06:22-07:35 (1h 13m): ... 2) ...".
    No date for today; a journey on another day than the first gets its own day."""
    now = now or datetime.now(UK)
    journeys = (data or {}).get("journeys")[:count] if (data or {}).get("journeys") else []
    head = f"{frm}>{to}"
    if not journeys:
        day = _day(when, now)
        return f"{head}{' ' + day if day else ''}: no trains found."
    first_day = _day(_dt(journeys[0].get("startDateTime")), now)
    head += f" {first_day}" if first_day else ""
    parts = []
    for n, j in enumerate(journeys, 1):
        day = _day(_dt(j.get("startDateTime")), now)
        label = f"{day} " if day != first_day and day else ""
        number = f"{n}) " if len(journeys) > 1 else ""
        parts.append(f"{number}{label}{describe_journey(j, live)}")
    return f"{head}:\n" + "\n\n".join(parts)  # a blank line between journeys


def _duration(minutes):
    """"45m", or "1h 06m" from an hour."""
    if not isinstance(minutes, int):
        return "?"
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02d}m"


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
            frm, to = _crs(leg.get("departurePoint")), _crs(leg.get("arrivalPoint"))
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
    """[(request id, sender code or None, text)] for the "ASK <id> [u<sender code>] <text>"
    messages, leaving out old ones. The sender code is a random id the phone gives each
    number, so a follow-up can be told apart without the number leaving the phone."""
    found = []
    for m in messages:
        match = re.match(r"ASK (\d+) (?:(u\d+) )?(.*)", m.get("message") or "", re.S)
        if not match:
            continue
        sent = datetime.fromtimestamp(m.get("time") or 0, UK)
        if now - sent > timedelta(minutes=MAX_AGE_MINUTES):
            print(f"Skipping old request {match.group(1)} from {sent:%H:%M}", flush=True)
            continue
        found.append((match.group(1), match.group(2), match.group(3).strip()))
    return found
