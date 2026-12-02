import { NextResponse } from "next/server";
import { SESSION_COOKIE, createSession, verifyPassword } from "@/lib/web-auth";
import { loginBlockedFor, recordLoginFailure } from "@/lib/web-rate-limit";

// POST /api/auth/login { password } — single-owner login (M1).
// Creates a new server-side session and sets it as an httpOnly cookie. No password is ever returned or logged.
export async function POST(req: Request) {
  const wait = loginBlockedFor();
  if (wait > 0) {
    return NextResponse.json(
      { detail: `Too many wrong passwords. Try again in ${wait} s.` },
      { status: 429, headers: { "Retry-After": String(wait) } },
    );
  }
  const body = await req.json().catch(() => null);
  const password = typeof body?.password === "string" ? body.password : "";
  if (!verifyPassword(password)) {
    recordLoginFailure();
    return NextResponse.json({ detail: "Invalid password." }, { status: 401 });
  }
  const token = createSession(); // fresh random token per login (P1-4)
  if (!token) {
    return NextResponse.json(
      { detail: "Web session is not configured on this server." },
      { status: 503 },
    );
  }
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
