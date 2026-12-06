// Audit P1-4: per-login random sessions, server-side store, logout and
// expiry invalidate. Run: npm test (node --test, built-in type stripping).
import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, test } from "node:test";

const store = await import("../lib/session-store.ts");

beforeEach(() => {
  process.env.XPLOCLONE_WEB_SESSION_DIR = mkdtempSync(join(tmpdir(), "xc-sess-"));
  process.env.XPLOCLONE_WEB_SESSION_SECRET = "test-secret";
});

test("every login gets a different random token", () => {
  const a = store.createSession();
  const b = store.createSession();
  assert.match(a, /^[0-9a-f]{64}$/);
  assert.notEqual(a, b);
  assert.ok(store.verifySession(a) && store.verifySession(b));
});

test("the token itself is never written to disk", () => {
  const t = store.createSession();
  const dir = process.env.XPLOCLONE_WEB_SESSION_DIR;
  for (const name of readdirSync(dir)) {
    assert.ok(!name.includes(t));
    assert.ok(!readFileSync(join(dir, name), "utf8").includes(t));
  }
});

test("logout invalidates the token server-side, other sessions survive", () => {
  const a = store.createSession();
  const b = store.createSession();
  store.destroySession(a);
  assert.equal(store.verifySession(a), false); // a copied cookie no longer works
  assert.equal(store.verifySession(b), true);
});

test("sessions expire after 12 hours", () => {
  const now = Date.now();
  const t = store.createSession(now);
  assert.equal(store.verifySession(t, now + store.SESSION_TTL_MS - 1000), true);
  assert.equal(store.verifySession(t, now + store.SESSION_TTL_MS + 1), false);
  assert.equal(store.verifySession(t, now), false); // deleted once seen expired
});

test("forged, malformed and old fixed-HMAC cookies are refused", () => {
  store.createSession();
  assert.equal(store.verifySession("a".repeat(64)), false);
  assert.equal(store.verifySession("../../etc/passwd"), false);
  assert.equal(store.verifySession(""), false);
  assert.equal(store.verifySession(undefined), false);
});

test("changing the secret logs everyone out; no secret means no login", () => {
  const t = store.createSession();
  process.env.XPLOCLONE_WEB_SESSION_SECRET = "rotated";
  assert.equal(store.verifySession(t), false);
  process.env.XPLOCLONE_WEB_SESSION_SECRET = "";
  assert.equal(store.createSession(), null);
});

test("the number of stored sessions is bounded", () => {
  const tokens = Array.from({ length: store.MAX_SESSIONS + 5 }, () => store.createSession());
  const dir = process.env.XPLOCLONE_WEB_SESSION_DIR;
  assert.ok(readdirSync(dir).length <= store.MAX_SESSIONS);
  assert.ok(store.verifySession(tokens.at(-1)));
});

test("a session remembers who logged in; old numeric sessions are the admin", () => {
  const t = store.createSession(Date.now(), { username: "ali", role: "member" });
  assert.deepEqual(store.getSession(t), { username: "ali", role: "member" });
  const a = store.createSession();
  assert.deepEqual(store.getSession(a), { username: "admin", role: "admin" });
});
