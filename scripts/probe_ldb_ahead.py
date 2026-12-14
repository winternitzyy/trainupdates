"""How far ahead National Rail's staff boards (LDBSVWS) can look: ask the
Westcliff board for trains to Barking at later times and days."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE = ("https://api1.raildata.org.uk/1010-live-arrival-and-departure-boards---staff-version1_0/"
        "LDBSVWS/api/20220120")
UK = ZoneInfo("Europe/London")
KEY = os.environ["NR_LDB_KEY"]

now = datetime.now(UK)
tomorrow = (now + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
for when in (now + timedelta(hours=3), tomorrow, tomorrow + timedelta(days=1),
             tomorrow + timedelta(days=3), tomorrow + timedelta(days=7)):
    url = (BASE + f"/GetArrDepBoardWithDetails/WCF/{when:%Y%m%dT%H%M%S}?"
           + urllib.parse.urlencode({"numRows": 10, "filterCRS": "BKG", "filterType": "to", "timeWindow": 120}))
    req = urllib.request.Request(url, headers={"x-apikey": KEY, "User-Agent": "trainupdates-probe",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        trains = data.get("trainServices") or []
        print(f"{when:%a %d %b %H:%M}: {len(trains)} trains: "
              + ", ".join(f"{s.get('std', '')[11:16]} {s.get('platform') or '-'}" for s in trains))
        if trains:
            s = trains[0]
            print("   calls:", [(l.get("crs"), str(l.get("sta"))[11:16]) for l in s.get("subsequentLocations") or []])
    except urllib.error.HTTPError as e:
        print(f"{when:%a %d %b %H:%M}: HTTP {e.code}: {e.read()[:300]!r}")
