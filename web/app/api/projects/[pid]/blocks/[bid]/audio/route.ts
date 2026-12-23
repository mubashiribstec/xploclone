import { proxyToApi, safeSegment } from "@/lib/api-proxy";
import { NextResponse } from "next/server";

type Ctx = { params: Promise<{ pid: string; bid: string }> };

function handler(method: "GET" | "POST") {
  return async (req: Request, ctx: Ctx) => {
    const p = await ctx.params;
    const pid = safeSegment(p.pid);
    const bid = safeSegment(p.bid);
    if (!pid || !bid) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
    return proxyToApi(req, `/v1/projects/${pid}/blocks/${bid}/audio`, { method, binary: method === "GET" });
  };
}
// GET: listen to one paragraph. POST {library_id}: use that generation for it.
export const GET = handler("GET");
export const POST = handler("POST");
