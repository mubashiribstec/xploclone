import { createHash, timingSafeEqual } from "crypto";

export {
  SESSION_COOKIE,
  createSession,
  destroySession,
  getSession,
  verifySession,
  type SessionUser,
} from "./session-store";

// Web login (M1 fix). Every page and every /api/* proxy route requires a
// valid session cookie. There is no signup. The owner ("admin") logs in
// with the password set via XPLOCLONE_WEB_PASSWORD_HASH (SHA-256 hex);
// since 2026-12-03 the people testing with him have member logins that
// the admin creates on the Users page, checked by the API (scrypt). Each login gets its own random,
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
