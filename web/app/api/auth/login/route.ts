import { NextResponse } from "next/server";
import { SESSION_COOKIE, createSession, type SessionUser, verifyPassword } from "@/lib/web-auth";
import { loginBlockedFor, recordLoginFailure } from "@/lib/web-rate-limit";
import { webLog } from "@/lib/server-log";

// POST /api/auth/login { username?, password } (M1; member logins 2026-12-03).
// No username (or "admin"): the owner password from XPLOCLONE_WEB_PASSWORD_HASH.
// Any other username: a member login, checked by the API (scrypt, api/users.py).
// Creates a new server-side session and sets it as an httpOnly cookie. No
// password is ever returned or logged.
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";

async function verifyMember(username: string, password: string): Promise<SessionUser | "down" | null> {
  try {
    const res = await fetch(`${API_URL}/v1/auth/verify`, {
      method: "POST",
      headers: { Authorization: `Bearer ${API_KEY}`, "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
      signal: AbortSignal.timeout(15_000),
    });
    if (res.status === 401) return null;
    if (!res.ok) return "down";
    const d = await res.json();
    return d?.role === "member" && typeof d.username === "string"
      ? { username: d.username, role: "member" }
      : null;
  } catch {
    return "down";
  }
}

export async function POST(req: Request) {
  const body = await req.json().catch(() => null);
  const password = typeof body?.password === "string" ? body.password : "";
  const username = typeof body?.username === "string" ? body.username.trim().toLowerCase().slice(0, 64) : "";
  const wait = loginBlockedFor(username || "admin");
  if (wait > 0) {
    return NextResponse.json(
      { detail: `Too many wrong passwords. Try again in ${wait} s.` },
      { status: 429, headers: { "Retry-After": String(wait) } },
    );
  }
  let user: SessionUser | null = null;
  if (!username || username === "admin") {
    user = verifyPassword(password) ? { username: "admin", role: "admin" } : null;
  } else {
    const member = await verifyMember(username, password);
    if (member === "down") {
      // Not the person's fault: no "wrong password", no strike against them.
      return NextResponse.json(
        { detail: "The voice server is not answering, so the password could not be checked. Try again in a minute." },
        { status: 503 },
      );
    }
    user = member;
  }
  if (!user) {
    recordLoginFailure(username || "admin");
    webLog("login failed", { username: username || "admin" }, "WARNING");
    return NextResponse.json({ detail: "Wrong username or password." }, { status: 401 });
  }
  const token = createSession(Date.now(), user); // fresh random token per login (P1-4)
  if (!token) {
    return NextResponse.json(
      { detail: "Web session is not configured on this server." },
      { status: 503 },
    );
  }
  webLog("login", { username: user.username, role: user.role });
  // Secure cookies are only stored by browsers over https (or on
  // localhost). Opening the UI as http://<vm-ip>:3000 on a LAN would
  // drop a Secure cookie and loop back to /login, so install.sh --lan
  // sets XPLOCLONE_WEB_COOKIE_SECURE=0. Default: Secure in production.
  const secureCookie =
    process.env.XPLOCLONE_WEB_COOKIE_SECURE === "0"
      ? false
      : process.env.NODE_ENV === "production";
  const res = NextResponse.json({ ok: true });
  res.cookies.set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: "strict",
    secure: secureCookie,
    path: "/",
    maxAge: 12 * 60 * 60, // 12 hours
  });
  return res;
}
