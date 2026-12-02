import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { SESSION_COOKIE, destroySession } from "@/lib/web-auth";

// POST /api/auth/logout — deletes the session on the SERVER (a copied
// cookie stops working too, audit P1-4), clears the cookie and sends the
// browser back to /login.
export async function POST(req: Request) {
  destroySession((await cookies()).get(SESSION_COOKIE)?.value);
  const res = NextResponse.redirect(new URL("/login", req.url));
  res.cookies.set(SESSION_COOKIE, "", { httpOnly: true, sameSite: "strict", path: "/", maxAge: 0 });
  return res;
}
