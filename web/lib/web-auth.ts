import { createHash, timingSafeEqual } from "crypto";

export { SESSION_COOKIE, createSession, destroySession, verifySession } from "./session-store";

// Single-owner web login (M1 fix). The web UI is an admin UI, not a
// public service: every page under (admin) and every /api/* proxy route
// requires a valid session cookie. There is no signup and no per-user
// account — one owner password, set via XPLOCLONE_WEB_PASSWORD_HASH
// (SHA-256 hex of the password). Each login gets its own random,
// server-side session (lib/session-store.ts, audit P1-4). If either
// variable is empty, logins are refused — there is no default password
// and no bypass.

function safeEqual(a: string, b: string): boolean {
  const ab = Buffer.from(a);
  const bb = Buffer.from(b);
  return ab.length === bb.length && timingSafeEqual(ab, bb);
}

export function hashPassword(password: string): string {
  return createHash("sha256").update(password, "utf8").digest("hex");
}

export function verifyPassword(password: string): boolean {
  const expected = (process.env.XPLOCLONE_WEB_PASSWORD_HASH ?? "").trim().toLowerCase();
  if (!expected || !password) return false;
  return safeEqual(hashPassword(password), expected);
}
