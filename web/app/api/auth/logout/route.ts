import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { SESSION_COOKIE, destroySession, getSession } from "@/lib/web-auth";
import { webLog } from "@/lib/server-log";

// POST /api/auth/logout — deletes the session on the SERVER (a copied
// cookie stops working too, audit P1-4), clears the cookie and sends the
// browser back to /login.
export async function POST(req: Request) {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  const user = getSession(token);
  destroySession(token);
  if (user) webLog("logout", { username: user.username });
  const res = NextResponse.redirect(new URL("/login", req.url));
  res.cookies.set(SESSION_COOKIE, "", { httpOnly: true, sameSite: "strict", path: "/", maxAge: 0 });
  return res;
}
