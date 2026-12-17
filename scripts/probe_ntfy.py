"""What went through the ntfy topic in the last hours: kind, time and the start of each message.
Never prints the topic itself. Usage: probe_ntfy.py [since, e.g. 2h]"""
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import textback  # noqa: E402

since = sys.argv[1] if len(sys.argv) > 1 else "2h"
topic = os.environ.get("NTFY_TOPIC")
if not topic:
    sys.exit("NTFY_TOPIC is not set")
messages = textback.poll(topic, since, os.environ.get("NTFY_SERVER") or "https://ntfy.sh",
                         os.environ.get("NTFY_TOKEN"))
print(f"{len(messages)} messages in the last {since}")
for m in messages:
    text = m.get("message") or ""
    sid = re.match(r"ASK \d+ (u\d+)", text)
    text = re.sub(r"\+?\d{10,}", "<NUM>", text)
    if sid:  # a short tag per sender code, to tell senders apart without showing the code
        text = f"[sender {hash(sid.group(1)) % 997}] " + text
    print(f"{datetime.fromtimestamp(m.get('time') or 0):%H:%M:%S}Z  {text[:90]!r}")
