import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, verifySession } from "./lib/session-store";

// Next.js 16 "proxy" (formerly middleware) — M1 fix.
// Every request except /login and /api/auth/* requires a valid owner
// session: a random per-login token looked up in the server-side session
// store (lib/session-store.ts, audit P1-4). Unauthenticated requests are
// redirected to /login. The /api/* proxy routes check the session again
// themselves (defence in depth) and rate-limit per session.
export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const publicPaths = ["/login", "/api/auth/login", "/api/auth/logout"];
  if (publicPaths.includes(pathname)) return NextResponse.next();
  if (verifySession(request.cookies.get(SESSION_COOKIE)?.value)) {
    return NextResponse.next();
  }
  // API clients get a 401, not a login-page redirect.
  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ detail: "Web login required." }, { status: 401 });
  }
  return NextResponse.redirect(new URL("/login", request.url));
}

// Not matched: static files, and /api/voices/<id>/call — a call recording is up
// to 200 MB and this step would buffer it whole (and cut it at
// proxyClientMaxBodySize). That route checks the session itself, as they all do.
export const config = {
  matcher: [
    "/((?!api/voices/[^/]+/call$|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
