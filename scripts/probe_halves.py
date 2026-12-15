"""Show what TfL's planner gives for each half of the trip, and what the text-back keeps."""
import os
import sys
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import textback

when = datetime.now(textback.UK)
if len(sys.argv) > 1:
    h, m = map(int, sys.argv[1].split(":"))
    when = when.replace(hour=h, minute=m, second=0, microsecond=0)
for frm, to in (("WCF", "BKG"), ("BKG", "STO")):
    data = textback.fetch_journeys(frm, to, when)
    print(f"== {frm}>{to} from {when:%a %H:%M}")
    for j in data.get("journeys") or []:
        legs = textback.train_legs(j)
        print("  ", j.get("startDateTime"), "->", j.get("arrivalDateTime"), "legs:",
              [((l.get("mode") or {}).get("id"), textback._hm(l.get("departureTime")),
                textback.leg_via(l)) for l in legs])
    kept = textback.find_journeys(frm, to, when, lambda a, b, w: textback.fetch_journeys(a, b, w), 3)
    print("   kept:", [j["startDateTime"][11:16] for j in kept])
