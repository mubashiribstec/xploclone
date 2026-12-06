import { createHmac, randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// Server-side web sessions (audit P1-4, 2026-12-03).
//
// Before: the cookie was HMAC(secret, fixed string) — the SAME value for
// every login, never expiring server-side, and logout only cleared the
// browser's copy (a copied cookie stayed valid until the secret changed).
//
// Now: every login gets a fresh random 256-bit token. The server keeps one
// small file per session (name = HMAC(secret, token), so the token itself
// is never on disk; content = expiry time). Pages, the proxy and every
// /api/* route look the session up; logout deletes it; it expires after
// 12 h. Changing XPLOCLONE_WEB_SESSION_SECRET invalidates every session.
// Files, not memory: the Next.js proxy and the route handlers are separate
// bundles, and a file store is shared by both (and survives a restart of
// the process, though not a recreated container — then you log in again).

export const SESSION_COOKIE = "xploclone-web-session";
export const SESSION_TTL_MS = 12 * 60 * 60 * 1000;
export const MAX_SESSIONS = 60; // the owner + the people testing with him, a few browsers each
const TOKEN_RE = /^[0-9a-f]{64}$/;
const ID_RE = /^[0-9a-f]{64}$/;

function secret(): string {
  return process.env.XPLOCLONE_WEB_SESSION_SECRET ?? "";
}

export function sessionDir(): string {
  return process.env.XPLOCLONE_WEB_SESSION_DIR || join(tmpdir(), "xploclone-web-sessions");
}

function idFor(token: string, key: string): string {
  return createHmac("sha256", key).update(`xploclone-web-session-v2:${token}`).digest("hex");
}

export type SessionUser = { username: string; role: "admin" | "member" };
const ADMIN: SessionUser = { username: "admin", role: "admin" };

// File content: {"exp": <ms>, "u": <username>, "r": <role>} (2026-12-03,
// member logins). A plain number is a session from before that change —
// only the admin could log in then.
function readSession(file: string): { exp: number; user: SessionUser } {
  let raw: string;
  try {
    raw = readFileSync(file, "utf8");
  } catch {
    return { exp: Number.NaN, user: ADMIN };
  }
  if (/^\d+$/.test(raw.trim())) return { exp: Number(raw), user: ADMIN };
  try {
    const d = JSON.parse(raw);
    const role = d.r === "member" ? "member" : "admin";
    const username = role === "admin" ? "admin" : String(d.u ?? "");
    if (!/^[a-z][a-z0-9_.-]{2,31}$/.test(username)) return { exp: Number.NaN, user: ADMIN };
    return { exp: Number(d.exp), user: { username, role } };
  } catch {
    return { exp: Number.NaN, user: ADMIN };
  }
}

function readExpiry(file: string): number {
  return readSession(file).exp;
}

function prune(dir: string, now: number): void {
  let names: string[];
  try {
    names = readdirSync(dir).filter((n) => ID_RE.test(n));
  } catch {
    return;
  }
  const live: { file: string; mtime: number }[] = [];
  for (const name of names) {
    const file = join(dir, name);
    const expires = readExpiry(file);
    if (!Number.isFinite(expires) || expires <= now) {
      try {
        unlinkSync(file);
      } catch {}
      continue;
    }
    try {
      live.push({ file, mtime: statSync(file).mtimeMs });
    } catch {}
  }
  // Keep the newest MAX_SESSIONS - 1, leaving room for the one being created.
  live.sort((a, b) => b.mtime - a.mtime);
  for (const old of live.slice(MAX_SESSIONS - 1)) {
    try {
      unlinkSync(old.file);
    } catch {}
  }
}

/** New random session token, or null if no session secret is configured. */
export function createSession(now: number = Date.now(), user: SessionUser = ADMIN): string | null {
  const key = secret();
  if (!key) return null;
  const dir = sessionDir();
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  prune(dir, now);
  const token = randomBytes(32).toString("hex");
  const file = join(dir, idFor(token, key));
  const content = JSON.stringify({ exp: now + SESSION_TTL_MS, u: user.username, r: user.role });
  writeFileSync(`${file}.tmp`, content, { mode: 0o600 });
  renameSync(`${file}.tmp`, file);
  return token;
}

/** Who is logged in with this token, or null. */
export function getSession(token: string | undefined | null, now: number = Date.now()): SessionUser | null {
  if (!token || !TOKEN_RE.test(token)) return null;
  const key = secret();
  if (!key) return null;
  const file = join(sessionDir(), idFor(token, key));
  const { exp, user } = readSession(file);
  if (!Number.isFinite(exp)) return null;
  if (exp <= now) {
    try {
      unlinkSync(file);
    } catch {}
    return null;
  }
  return user;
}

export function verifySession(token: string | undefined | null, now: number = Date.now()): boolean {
  return getSession(token, now) !== null;
}

/** Logout: the token stops working everywhere, not only in this browser. */
export function destroySession(token: string | undefined | null): void {
  if (!token || !TOKEN_RE.test(token)) return;
  const key = secret();
  if (!key) return;
  try {
    unlinkSync(join(sessionDir(), idFor(token, key)));
  } catch {}
}
