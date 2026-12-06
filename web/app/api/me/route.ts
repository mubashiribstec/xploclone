import { NextResponse } from "next/server";
import { requireWebSession } from "@/lib/web-rate-limit";

// GET: who is logged in (for the nav and pages). No API call.
export async function GET(req: Request) {
  const session = requireWebSession(req);
  if (!session.ok) {
    return NextResponse.json({ detail: "Web login required." }, { status: session.status });
  }
  return NextResponse.json(session.user);
}
