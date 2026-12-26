// TRAINCLIFF PHONE SCRIPT
//
// What the Tasker phone does with Traincliff messages. Tasker fetches this file from the
// repository (at most every 5 minutes) and runs it, so a change pushed here reaches the phone
// without a new import. Textcliff (Men / Women) does not use it.
//
// Tasker gives it (as local variables):
//   kind     "ntfy" (a message from the checker) or "sms" (a text starting with Traincliff)
//   message, topic, msgid               the ntfy message
//   body, from                          the text and its sender
//   trainlist, admins, women, womenro   label numbers, comma separated
//   round, result, jsstate              which round this is, the last post's HTTP code, and
//                                       what this script kept from the round before
// It answers with steps for Tasker to carry out, in order:
//   n = how many; ty<k> = SMS | ALERT | POST | WAIT, then
//   SMS:  ad<k> number, tx<k> text, si<k> "1" or "2" (the SIM)
//   ALERT: tx<k> the alert, for the Tasker task Traincliff send (everyone in the Traincliff label)
//   POST: ad<k> URL, tx<k> body (the HTTP code comes back as "result" in the next round)
//   WAIT: tx<k> seconds
// and next = "again" (run this script once more, after the steps) or "done".
// Phone numbers stay on the phone: only request ids and sender codes go to ntfy.
// No percent sign in this file (Tasker could read it as a variable).

(function () {
  var TRAINCLIFF = /^\s*train[\s-]*(cliffe?|clif|lift)\b/i;
  var PHONE = /^\+\d{10,}$/;
  var RETRY_WAITS = [10, 30, 60]; // seconds before each retry of a failed post
  var UNAVAILABLE = "Traincliff: the Traincliff service is not available now. Please try again in a " +
    "few minutes. If it still isn't working, please report it to the Traincliff admin.";
  var NO_TOPIC = "Traincliff is not set up on this phone yet (no ntfy topic).";
  var DOWN = "Traincliff: the train checker has stopped (no signal for 50 minutes). It should restart " +
    "by itself; you'll get a text when it's running again.";
  var BACK = "Traincliff: the train checker is running again.";

  function str(v) { return v === undefined || v === null ? "" : String(v); }
  function input(name) {
    var v = str(local(name));
    return v.charCodeAt(0) === 37 ? "" : v; // an unset Tasker variable reads as its own name
  }
  function store(name) {
    var v = str(global(name));
    return v.charCodeAt(0) === 37 ? "" : v;
  }
  function list(name) {
    return input(name).split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; });
  }

  var steps = [];
  var women = list("women").concat(list("womenro"));
  function sim(number) { return women.indexOf(number) >= 0 ? "2" : "1"; }
  function text(number, body) {
    if (PHONE.test(number)) steps.push(["SMS", number, body, sim(number)]);
  }
  function textAll(numbers, body) {
    var seen = {};
    numbers.forEach(function (n) { if (!seen[n]) { seen[n] = 1; text(n, body); } });
  }
  function post(body) {
    steps.push(["POST", "https://ntfy.sh/" + store("TcTopic"), body, ""]);
  }
  function pause(seconds) { steps.push(["WAIT", "", String(seconds), ""]); }

  function finish(next, state) {
    steps.forEach(function (s, k) {
      setLocal("ty" + (k + 1), s[0]);
      setLocal("ad" + (k + 1), str(s[1]));
      setLocal("tx" + (k + 1), str(s[2]));
      setLocal("si" + (k + 1), str(s[3]));
    });
    setLocal("n", String(steps.length));
    setLocal("next", next);
    setLocal("jsstate", state ? JSON.stringify(state) : "{}");
  }

  // ---------------------------------------------------------------- from the checker

  function fromChecker() {
    var m = input("message");
    if (/^ASK\s/.test(m)) return; // the phone's own request, echoed back by ntfy
    var match;
    if ((match = /^PING (\d+)/.exec(m))) { // the checker is running
      setGlobal("TcPingAt", match[1]);
      if (store("TcDown") === "1") {
        textAll(list("admins"), BACK);
        setGlobal("TcDown", "0");
      }
      return;
    }
    if (/^PING\s/.test(m)) return;
    if ((match = /^CHECK (\d+)/.exec(m)) || /^CHECK\s/.test(m)) { // no PING since then: stopped
      if (store("TcDown") === "1") return;
      var since = match ? Number(match[1]) : NaN;
      var pingAt = /^\d+$/.test(store("TcPingAt")) ? Number(store("TcPingAt")) : NaN;
      if (isNaN(since) || isNaN(pingAt) || since - pingAt >= 0) {
        setGlobal("TcDown", "1");
        textAll(list("admins"), DOWN);
      }
      return;
    }
    if (/^SETTINGS\s/.test(m)) {
      setGlobal("TcSettings", m.replace(/^SETTINGS\s+/, ""));
      if (/^\w/.test(input("topic"))) setGlobal("TcTopic", input("topic"));
      return;
    }
    if ((match = /^REPLY (\d+) /.exec(m))) { // an answer: text it to whoever asked
      var pending = store("TcPending");
      var who = new RegExp("(^|;)" + match[1] + "=(\\+\\d+);").exec(pending);
      if (!who) return; // already answered (or too old)
      setGlobal("TcPending", pending.replace(new RegExp("(^|;)" + match[1] + "=[^;]*;"), "$1"));
      text(who[2], m.slice(match[0].length));
      return;
    }
    if (/^Traincliff Alerts:/.test(m)) {
      // ntfy can deliver the same alert twice: send each one once.
      var key = input("msgid") || m;
      if (store("TcLastAlert") === key) return;
      setGlobal("TcLastAlert", key);
      steps.push(["ALERT", "", m, ""]); // Traincliff send texts everyone in the Traincliff label
    }
  }

  // ---------------------------------------------------------------- texts to the phone

  function remember(name, entry, limit) {
    var v = store(name);
    if (v.indexOf(";") < 0 || v.length >= limit) v = ";";
    setGlobal(name, v + entry + ";");
  }

  function fromText(state) {
    var body = input("body");
    var from = input("from").replace(/^0/, "+44");
    if (!TRAINCLIFF.test(body)) return null;
    if (state.rid) { // a round after the request was posted
      if (/^2/.test(input("result"))) return null;
      if (state.tries <= RETRY_WAITS.length) {
        pause(RETRY_WAITS[state.tries - 1]);
        post(state.ask);
        state.tries += 1;
        return state;
      }
      text(from, UNAVAILABLE);
      return null;
    }
    var members = list("trainlist");
    if (!/^\w/.test(store("TcTopic"))) {
      if (members.indexOf(from) >= 0) text(from, NO_TOPIC);
      return null;
    }
    if (members.indexOf(from) < 0) {
      post("NOTE " + Date.now() + " sender not in the Traincliff label");
      return null;
    }
    var rid = String(Date.now());
    remember("TcPending", rid + "=" + from, 2000);
    // A random code per number, so the checker can tell a follow-up ("Traincliff next")
    // without the number leaving the phone.
    var senders = store("TcSenders");
    var known = new RegExp("(u\\d+)=" + from.replace(/\+/g, "\\+") + ";").exec(senders);
    var sid = known ? known[1] : "u" + rid;
    if (!known) remember("TcSenders", sid + "=" + from, 3000);
    var ask = "ASK " + rid + " " + sid + " " + body;
    post(ask);
    return { rid: rid, ask: ask, tries: 1 };
  }

  // ---------------------------------------------------------------- run

  var state = {};
  try { state = JSON.parse(input("jsstate") || "{}"); } catch (e) { state = {}; }
  if (input("kind") === "sms") {
    var more = fromText(state);
    finish(more ? "again" : "done", more);
  } else {
    fromChecker();
    finish("done");
  }
})();
