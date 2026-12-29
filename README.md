# Train updates

Texts you when **c2c** or the **Suffragette line** (London Overground, Gospel Oak to Barking Riverside) has problems, and again when the line is back to Good Service.

Line statuses come from the [TfL Unified API](https://api.tfl.gov.uk/). For c2c, live status comes first from c2c's own website (the same status box shown on c2c-online.co.uk), which usually reports problems before anyone else; National Rail's Knowledgebase Incidents feed adds start times and the weekend's planned works (needs the `NR_INCIDENTS_KEY` secret from the Rail Data Marketplace). If either is unavailable, TfL is used. Texts are sent either from an Android phone's own SIM (via [ntfy](https://ntfy.sh) and Tasker, see below) or through [PureSMS](https://www.puresms.co.uk/). A GitHub Actions workflow checks the lines every minute. At night alerts pause only once the last trains have gone on all four boards (WCF and BKG on c2c, STO and BKG on the Suffragette line, or from 02:00 if the boards can't be read) and start again at 05:00; text-back answers all night. Each run checks for about 5.5 hours. 10 minutes in, it books the next run, which waits in the queue and starts as soon as this one ends, even if GitHub loses the machine running it (this happened 4 times between late November and December). A backup schedule every 2 hours, which GitHub often runs late, is a last resort, and a Claude scheduled task checks every hour and restarts the checker if no run is going.

**Down alert.** Every 15 minutes the checker posts a silent `PING <time>` to ntfy and books a `CHECK <time>` that ntfy delivers 50 minutes later. When a CHECK reaches the phone and no PING has come since its time, the phone texts everyone in the contact label **Traincliff Admin**: "the train checker has stopped", and "running again" once PINGs come back. No down text is sent between 00:00 and 06:30 or over Shabbat / Yom Tov; a CHECK is booked for an hour after instead. Put your own number (never the phone's own) in the Traincliff Admin label.

The repo needs to be public: Actions minutes are free and unlimited for public repos, but running all day would use up a private repo's monthly allowance. Your secrets stay private either way.

Every Thursday from 18:00 UK time you also get one text previewing the coming weekend: whether each line is running normally or has planned works on Saturday and Sunday. Each day shows only the notices for that day (TfL lists notices for other days too), without the dates at the front, for example:

```
Traincliff Alerts: Train status for the coming weekend.
Sat 17 Oct: c2c: running normally, no planned works. Suffragette: running normally, no planned works.
Sun 18 Oct: c2c: running normally, no planned works. Suffragette: Part Closure. No service between Barking and Barking Riverside, please use local London Buses services.
```

Over Shabbat and Yom Tov no texts are sent. The pause starts at candle lighting in Westcliff-on-Sea (18 minutes before sunset the evening before) and ends 72 minutes after sunset on the last day (Rabbeinu Tam), with 5 extra minutes either side. Yom Tov follows the diaspora calendar (two-day festivals), and back-to-back Yom Tov and Shabbat days are treated as one pause. `python scripts/verify_shabbat.py` checks the dates and times against Hebcal. When it ends you get one text only if a line is still disrupted, saying when the disruption started (not for a planned closure, where that would only be when TfL posted the notice):

```
Traincliff Alerts: c2c: Severe Delays since Sat 14:32. Signal failure at Upminster. Still disrupted.
```

## Setup

1. In your PureSMS dashboard, set up a sender (for example `TrainAlert`, up to 11 letters) and create an API key.
2. Optional: register at the [TfL API portal](https://api-portal.tfl.gov.uk/) for an app key, which raises the rate limit.
3. In the GitHub repo, go to **Settings → Secrets and variables → Actions** and add these secrets:

   | Secret | Example |
   |---|---|
   | `PURESMS_API_KEY` | your PureSMS API key |
   | `PURESMS_SENDER` | `TrainAlert` (must match the sender in your dashboard) |
   | `ALERT_TO_NUMBER` | `+447700900123` (separate several numbers with commas) |
   | `TFL_APP_KEY` | optional |

4. Make sure this is on the default branch, then open **Actions → Train alerts → Run workflow** to start checking.
5. To check SMS works, open **Actions → Send test SMS → Run workflow**. Pick **Current status**, **Weekend preview** or **After Shabbat**.

## Who reports c2c disruptions first

Each c2c disruption gets a row in [`disruption_log.csv`](disruption_log.csv): the time c2c's website, TfL and National Rail each first reported it, which was first, and by how many minutes. c2c and TfL times are when our minute-by-minute check first saw the problem; the National Rail time is when it created the incident. The file is updated at the end of each 5.5-hour run, and no times are recorded during quiet hours or Shabbat/Yom Tov.

## How the next trains are running

When a line is reported disrupted, updated, or back to Good Service, the text also lists the next 3 trains each way on both legs of the journey, read from live departure boards only at the moment the text is sent:

- Suffragette: STO to BKG and BKG to STO, from the same National Rail staff boards, with TfL's live board (no key needed) as the fallback if National Rail can't be read.
- c2c: WCF to BKG and BKG to WCF, from National Rail's Live Arrival and Departure Boards - Staff Version on the Rail Data Marketplace (TfL has no live boards for c2c). Needs its consumer key as the secret `NR_LDB_KEY`; without it c2c texts just leave the trains out.

Each train is written as cancelled, *N* minutes delayed, or on time (c2c trains taking the longer route are marked "(via Rainham)" or "(via Ockendon)"), e.g. `STO to BKG: 14:05 cancelled, 14:20 3 minutes delayed, 14:35 on time.` While the line is disrupted, the times start with "This is currently displayed on the departure boards:".

c2c problems that only affect the long routes are not texted either: when c2c's website names only the Rainham or Ockendon routes, or the announcement only names places on them (Rainham, Purfleet, Grays, Tilbury, Ockendon, Chafford Hundred, Stanford-le-Hope, Dagenham Dock) and none on our way or the whole network, c2c is treated as Good Service. If c2c's website also marks the Basildon route but the announcement still only names those places (e.g. "Delays to services via Tilbury Town"), it is texted only once TfL or National Rail also report a c2c problem that isn't only on the long routes.

c2c trains are shown only if they run via Basildon, our usual route, and board alerts only count those. The long trains via Rainham or Ockendon are left out. If the board shows no trains via Basildon at all, for example during engineering works, the long trains are shown and alerted on instead, because they are the only option.

## Problems on the departure boards that nobody has announced

c2c, TfL and National Rail don't always announce a disruption: a few cancelled or late trains can show on the departure boards while the official status stays at Good Service. So every minute the checker also reads the boards for the journey (the same boards as above) and texts when, among trains due in the next hour, **2 or more trains are cancelled or at least 5 minutes late** (2 cancelled, 2 late, or 1 of each), as long as the line isn't already officially disrupted:

```
Traincliff Alerts: c2c: 1 train cancelled and 1 train delayed. This is most likely a temporary issue or a developing disruption as c2c haven't reported it yet. This is currently displayed on the departure boards: WCF to BKG: 08:20 cancelled, 08:35 7 minutes delayed. Next trains: 08:47 on time, 09:05 on time. Text back "Traincliff" for the current status and more details.
```

Only last-minute cancellations count: a train seen running that is cancelled in the last 30 minutes before it is due. Trains cancelled earlier than that (or already cancelled when they first show on the board) are planned and left out. What the boards showed is remembered between runs.

The alert is texted once, ending `Text back "Traincliff" for the current status and more details.`; further cancellations don't send more texts. There is no text when the boards clear up; after 15 minutes with no problems, the next problem is a new alert. If the disruption is then announced officially, the normal alerts take over. **Actions → Send test SMS → Board check** shows what the board alert would say right now.

### Text-back log

Each text-back question gets one "Text-back log:" line in the checker's log, for a weekly review of how people use it: a 4-character tag per sender (not the number or the phone's sender code), what they texted (long numbers masked), how it was read (journey, status, help, more, earlier, not understood, sorry) and the start of the answer. The repository is public, so its Actions logs are too.

### Suffragette: South Tottenham to Barking only

Our Suffragette trains only use South Tottenham to Barking, so a problem TfL places only outside that stretch isn't texted: e.g. "No service between Barking and Barking Riverside" or "between Gospel Oak and Upper Holloway", with Good Service on the rest of the line. The same goes for a notice that only has trains terminating early after they have passed through the stretch, e.g. "the 2303 train from Barking Riverside to Gospel Oak will terminate at Upper Holloway". A problem naming no section, a section that reaches into the stretch (e.g. "between Barking Riverside and Woodgrange Park"), or delays "on the rest of the line" is texted. Texting back "Traincliff" still shows the full TfL status.

### One text per disruption

A disruption is texted once, when it starts, short: the status and, for c2c, c2c's own headline. The details and live trains are in the text-back reply.

```
Traincliff Alerts: c2c: Minor disruption. Cancellations to services on all routes - Text back "Traincliff" for the current status and more details.
Traincliff Alerts: Suffragette: Minor Delays - Text back "Traincliff" for the current status and more details.
Traincliff Alerts: Suffragette: Reduced Service. 05:48 and 06:24 trains not running Tue 15 - Fri 18 Dec - Text back "Traincliff" for the current status and more details.
Traincliff Alerts: c2c: back to Good Service.
```
 Nothing more is texted while it lasts (changes, worse or better, aren't texted) until the line is back to Good Service, which is texted.

A planned Reduced Service that names its trains and days (TfL shows it only around those trains' times each day) is texted once, on the first day, with its days. There is no "back to Good Service" or morning text when it comes and goes on the following days. After its last day it is forgotten, and any other disruption in the meantime is texted as usual.

### Morning update and brief all-clears

While a line stays disrupted nothing else is texted, so at 06:30 each day it sends one "Morning update:" text for any line still disrupted (not for planned works: a "Planned ..." status, or notices that all name their own days, which were texted with their dates when they started), with the live trains (`MORNING_REMINDER`, "" to turn off). A disrupted line has to read Good Service for 15 minutes before "back to Good Service" is sent, so a source briefly not loading doesn't send a false all-clear. A disruption whose start was already texted that morning (e.g. a notice TfL puts up at 05:45) gets no morning text.

## Sending texts from a phone (ntfy + Tasker)

When the `NTFY_TOPIC` secret is set, each text is published to that [ntfy](https://ntfy.sh) topic instead of PureSMS. An Android phone subscribed to the topic passes it to Tasker, which sends it as an SMS from the phone's SIM. If ntfy can't be reached and the PureSMS secrets are still set, the text goes through PureSMS instead.

On the phone:

1. Install **ntfy** and **Tasker**. Turn off battery optimisation for both (Settings → Apps → *app* → Battery → Unrestricted).
2. In ntfy, subscribe to a topic with a long random name, e.g. `trainalerts-7Kq9xV2mPz4w`. Anyone who knows the name can post to it, so keep it private.
3. In Tasker, create a profile named `Train alerts`: **Event → System → Intent Received**, Action `io.heckel.ntfy.MESSAGE_RECEIVED`.
4. Give it a task:
   - **If** `%topic` `~` *your topic name*
   - **Phone → Send SMS**: Number *the number to text*, Message `%message` (one Send SMS per recipient)
   - **End If**
5. Test: in the ntfy app, open the topic and send `Test from ntfy`. The phone should text it to you.
6. In GitHub, add the topic name as the secret `NTFY_TOPIC`. Then run **Actions → Send test SMS** to check the whole path.

Optional pause by text: add profiles **Event → Phone → Received Text** (Sender: your number, Content `STOP` / `START`) whose tasks run **Tasker → Profile Status**, Name `Train alerts`, Set Off / On.

## Text-back: ask the phone for trains

Anyone in the phone's **Traincliff** contact label can text the phone and get an answer within about 20 seconds:

- `Traincliff` or `Traincliff status` – the status of c2c and the Suffragette line, with the next trains on all 4 legs.

  ```
  Traincliff:
  c2c: Good Service.
  WCF to BKG:
  11:22 on time, 11:38 on time, 11:52 on time.
  BKG to WCF:
  11:33 on time, 11:48 on time, 12:03 on time.
  Suffragette: Good Service.
  STO to BKG:
  11:23 on time, 11:37 on time, 11:52 on time.
  BKG to STO:
  11:24 on time, 11:42 on time, 11:55 on time.
  ```

- `Traincliff WCF to STO` – the next 2 full journeys on the Basildon line (just 1 with "next"), with the change at Barking (any change of 1 minute or more, which TfL's own planner won't give; under 4 minutes is marked; with a 1-minute change, the train before that makes the same connection with more time is given too), platforms and platforms for trains up to about a day ahead and live delays for trains in the next 2 hours (from the departure boards). Journeys on the long trains via Rainham or Ockendon are only given when no direct train goes via Basildon, and are marked "via Ockendon". A journey with a change on the way to or from Barking (e.g. a fast train that doesn't stop at Barking, then a stopping one) is given when it gets there sooner than the direct trains. If there is no direct train at all (e.g. engineering works), journeys with a replacement bus (marked BUS) or an extra change are given.
- Stations, a time and a day can be in any order, with other words ignored: `Traincliff next` (just the next train, both ways: before 14:00 towards South Tottenham first, from 14:00 towards Westcliff first), `Traincliff next WCF` (the next train from Westcliff to South Tottenham), `Traincliff from STO` / `Traincliff to STO`, `Traincliff to STO`, `Traincliff barking` (Barking both ways), `Traincliff 2pm`, `Traincliff 14:00 tomorrow`, `Traincliff STO sunday 10am`, `Traincliff 21/12 8.15`, `Traincliff first train friday`, `Traincliff next week Tuesday` / `next tuesday` (Tuesday next week), `Traincliff in the morning`, `Traincliff tonight`, `Traincliff in 30 min`. A time that has passed today means tomorrow. A day with no time means 06:00. "stop" is read as STO, since phones autocorrect it.
- Asking the same again within 20 minutes (or texting `Traincliff more` / `later`) gives the journeys after the ones just sent, and `Traincliff earlier` gives the ones just before. For this the phone gives each number a random code (`u` and digits), which is the only thing about the sender that goes through ntfy.
- Answers are kept short and easy to read, one line per journey and per train, e.g.

  ```
  Traincliff: WCF>STO Wed:
  1) 07:29-08:28 (59m)
  07:29 Plat.1 > Basildon 07:42
  07:48 Plat.1 > BKG 08:08
  08:09 (1m) Plat.8 > STO 08:28

  2) 07:38-08:44 (1h 06m)
  ...
  ```

  Station codes; a change is the arrival at the end of one line and the next train's time at the start of the next; Plat. = platform; OT = on time, +3m = 3 minutes late, late = late with no estimate, CANC = cancelled; "(2m)" after a time at Barking = a quick change. Journeys, and the two directions, are separated by a blank line. No date for today; "Tue" for another day this week, "Tue 22/12" further ahead.
- `Traincliff help` – the list of commands.

How it works: the Tasker task *Traincliff text-back* (through `tasker/phone.js`) posts `ASK <id> <sender code> <text>` to the ntfy topic. Only the id goes to ntfy; the sender's number stays on the phone. The checker reads the topic every 10 seconds and posts `REPLY <id> <answer>`, and Tasker texts the answer back to the number that asked (Sim 2 for people in the Women label, otherwise Sim 1). Requests older than 10 minutes, and requests on Shabbat and Yom Tov, are not answered. If the phone can't post a question (no signal, or ntfy doesn't answer), it tries 3 more times (after 10, 30 and 60 seconds, about 4 minutes at most). The checker answers each id once, so a resent question gets one answer. If all 4 tries fail, the sender gets: "Traincliff: the Traincliff service is not available now. Please try again in a few minutes. If it still isn't working, please report it to the Traincliff admin."

Test it without the phone: **Actions → Send test SMS**, choose *Text-back*, type the question and tick *dry run*.

## Phone settings sent through ntfy

`tasker/settings.json` holds the Textcliff keyword, the bounce text and the footer. **For now Textcliff keeps its original tasks and doesn't use these** (`USE_SETTINGS = False` in `scripts/make_tasker.py`); the phone only takes the ntfy topic from the SETTINGS message. The Men / Women Textcliff tasks just stop on a Traincliff request, so it isn't bounced or forwarded. The checker posts it as `SETTINGS {...}` whenever it changes, and once a day. Tasker saves it (and the ntfy topic) in `%TcSettings` / `%TcTopic`, so changing the file in GitHub updates the phone without importing anything. With no internet the phone keeps using the saved copy. `{name}`, `{number}`, `{time}` and `{date}` in the footer become the sender's name, number, time and date.

**Changes without a new import.** What the phone does with Traincliff (alerts, text-back, the down and back texts, retries, the wording) is in `tasker/phone.js`. The Tasker tasks only look up the labels, fetch that file from this repository (from the default branch, at most every 5 minutes, so a pushed change reaches the phone within about 10 minutes) and run it, then send the texts, posts and waits it asks for. A fetched file is kept only if it is the script and reads as JavaScript; otherwise the phone keeps its last copy. If the script can't run at all, someone who texts Traincliff gets the "not available" text and ntfy gets `NOTE phone script error: ...`, which the checker logs. Only a change to the Tasker steps themselves (for example a new label to look up) still needs an import. Anyone who can push to this repository can change what the phone texts, so keep write access to yourself. `tests/test_phone_script.py` runs the script the way Tasker does (needs Node).

The Tasker project is made by `python scripts/make_tasker.py`, which writes `tasker/Textcliff.prj.xml`.

## Example messages

```
c2c: Severe Delays. C2C: Signal failure at Upminster. Trains may be cancelled or delayed by up to 20 minutes.
c2c: back to Good Service.
```

## Run locally

```sh
DRY_RUN=1 python train_alerts.py   # prints messages without sending them
python -m unittest discover -s tests
```

To watch other lines, set `TRAIN_LINES` to TfL line IDs, for example `c2c,suffragette,district`.
