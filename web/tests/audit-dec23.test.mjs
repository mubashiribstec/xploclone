// Regressions found in the audit of 2026-12-23.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { duration, voiceState, wavFromPcm16 } from "../lib/client.ts";
import { MAX_LOGIN_FAILURES_ALL_PER_MIN, MAX_LOGIN_FAILURES_PER_MIN, loginBlockedFor, recordLoginFailure } from "../lib/login-limit.ts";
import { DEFAULTS, styleFor } from "../lib/style.ts";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

test("wrong passwords for one name do not lock out another", () => {
  const t = 1000;
  for (let i = 0; i < MAX_LOGIN_FAILURES_PER_MIN; i++) recordLoginFailure("ali", t + i);
  assert.ok(loginBlockedFor("ali", t + 10) > 0);
  assert.equal(loginBlockedFor("admin", t + 10), 0);
  assert.equal(loginBlockedFor("ali", t + 75), 0, "free again after a minute");
});

test("guessing over many names is still stopped", () => {
  const t = 5000;
  for (let i = 0; i < MAX_LOGIN_FAILURES_ALL_PER_MIN; i++) recordLoginFailure(`guess${i}`, t);
  assert.ok(loginBlockedFor("admin", t + 1) > 0);
});

test("call recordings bypass proxy.ts, which would cut them silently", () => {
  const src = read("proxy.ts").match(/"(\/\(\(\?!api\/voices[^"]+)"/)?.[1];
  assert.ok(src, "matcher found");
  const re = new RegExp(`^${JSON.parse(`"${src}"`)}$`);
  assert.ok(!re.test("/api/voices/ali-en-us/call"));
  for (const p of ["/", "/voices", "/api/voices", "/api/voices/ali-en-us/call-candidates", "/api/voices/ali-en-us/takes/x"]) assert.ok(re.test(p), p);
});

test("the proxy body limit is above every upload that goes through it", () => {
  const mb = Number(read("next.config.ts").match(/proxyClientMaxBodySize: "(\d+)mb"/)[1]);
  assert.ok(mb > 40, "a take may be 40 MB (api/takes.py)");
});

test("the call route checks the session itself", () => {
  assert.match(read("app/api/voices/[voiceId]/call/route.ts"), /const session = requireWebSession\(req\);\s+if \(!session\.ok\)/);
});

test("only changed knobs are sent with a preset", () => {
  assert.deepEqual(styleFor("warm", DEFAULTS.warm), { preset: "warm" });
  assert.deepEqual(styleFor("warm", { ...DEFAULTS.warm, temperature: 0.5 }), { preset: "warm", temperature: 0.5 });
});

test("the preset numbers on the page equal the server's", () => {
  const py = readFileSync(new URL("../../api/prosody.py", import.meta.url), "utf8");
  for (const [id, knobs] of Object.entries(DEFAULTS)) {
    const block = py.match(new RegExp(`"${id}"\\s*:\\s*(?:\\w+\\()?([^)}]+)`))?.[1];
    assert.ok(block, id);
    for (const [k, v] of Object.entries(knobs)) assert.match(block, new RegExp(`${k}"?\\s*[:=]\\s*${v}0*\\b`), `${id}.${k}`);
  }
});

test("a streamed result becomes a valid WAV", async () => {
  const pcm = new Uint8Array([1, 0, 2, 0]);
  const b = new Uint8Array(await wavFromPcm16(pcm).arrayBuffer());
  const v = new DataView(b.buffer);
  assert.equal(new TextDecoder().decode(b.slice(0, 4)), "RIFF");
  assert.equal(v.getUint32(24, true), 24000);
  assert.equal(v.getUint32(40, true), 4);
  assert.deepEqual([...b.slice(44)], [...pcm]);
});

test("states and durations in plain words", () => {
  assert.equal(voiceState({ status: "loaded" }).ready, true);
  assert.equal(voiceState({ status: "unavailable", reason: "no_recording" }).text, "No recording yet");
  assert.equal(duration(8.4), "8 s");
  assert.equal(duration(185), "3 min 05 s");
});
