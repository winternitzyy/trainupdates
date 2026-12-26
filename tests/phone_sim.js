// Plays the Tasker side of the Traincliff tasks (scripts/make_tasker.py runner()) for tests:
// runs the fixed JavaScript and tasker/phone.js with Tasker's variable functions, and carries
// out the steps the script gives. Reads a JSON case on stdin, prints what happened as JSON.
"use strict";
const fs = require("fs");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const js = input.js; // the fixed JavaScript from make_tasker.py
const globals = Object.assign({}, input.globals || {});
const done = { texts: [], posts: [], waits: [], alerts: [], fetched: 0, errors: [] };

function run(events) {
  for (const ev of events) {
    let locals = Object.assign({}, ev.locals, input.labels);
    const env = {
      local: (n) => (n in locals ? locals[n] : "%" + n),
      global: (n) => (n in globals ? globals[n] : "%" + n),
      setLocal: (n, v) => { locals[n] = String(v); },
      setGlobal: (n, v) => { globals[n] = String(v); },
    };
    const exec = (code) => new Function("local", "global", "setLocal", "setGlobal", code)(
      env.local, env.global, env.setLocal, env.setGlobal);
    exec(js.due);
    if (locals.fetch === "1") {
      done.fetched += 1;
      if (input.serve !== null) {
        locals.http_response_code = "200";
        locals.http_data = input.serve;
      } else {
        delete locals.http_data;
        locals.http_response_code = "%http_response_code";
      }
      exec(js.keep);
    }
    const postResults = (ev.postResults || []).slice();
    for (let round = 1; round <= input.rounds; round++) {
      if (/^done$/.test(locals.next || "")) continue;
      locals.round = String(round);
      exec(js.run);
      const n = Number(locals.n || 0);
      for (let i = 1; i <= n; i++) {
        const ty = locals["ty" + i], ad = locals["ad" + i], tx = locals["tx" + i];
        if (ty === "SMS") done.texts.push([ad, tx, locals["si" + i] === "2" ? 2 : 1]);
        if (ty === "POST") {
          done.posts.push([ad, tx]);
          locals.result = postResults.length ? postResults.shift() : "200";
        }
        if (ty === "WAIT") done.waits.push(Number(tx));
        if (ty === "ALERT") done.alerts.push(tx);
      }
    }
    if (locals.err) done.errors.push(locals.err);
    done.last = locals;
  }
}

run(input.events);
done.globals = globals;
process.stdout.write(JSON.stringify(done));
