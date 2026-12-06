import { NextResponse } from "next/server";
import { proxyToApi } from "@/lib/api-proxy";

// GET: the logged-in person's voices (admin: ?all=1 lists everyone's, for
// management only). POST {person, variant}: a new voice of YOUR OWN voice;
// it stays unusable until its consent statement is recorded (Record page).
export async function GET(req: Request) {
  const all = new URL(req.url).searchParams.get("all") === "1";
  const res = await proxyToApi(req, `/v1/voices${all ? "?all=1" : ""}`);
  if (res.status === 502) return NextResponse.json({ voices: [] }, { status: 502 });
  return res;
}

export async function POST(req: Request) {
  return proxyToApi(req, "/v1/voices", { method: "POST", perMin: 20 });
}
