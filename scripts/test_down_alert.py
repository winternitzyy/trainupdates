"""Test the phone's down alert: a CHECK as if the checker had stopped, then a PING a minute
later. The Traincliff Admin label gets "the train checker has stopped", then "running again".
Nobody in the Traincliff label is texted. Never prints the topic."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import train_alerts  # noqa: E402

topic = os.environ.get("NTFY_TOPIC")
if not topic:
    sys.exit("NTFY_TOPIC is not set")
quiet = {"X-Priority": "1", "X-Tags": "heartbeat"}


def send(body):
    train_alerts.send_ntfy(body, topic, os.environ.get("NTFY_SERVER"), os.environ.get("NTFY_TOKEN"), quiet)
    print(f"Sent {body.split()[0]}", flush=True)


send(f"CHECK {int(time.time())}")  # no PING after this time yet, so: stopped
time.sleep(60)
send(f"PING {int(time.time())}")   # and back
