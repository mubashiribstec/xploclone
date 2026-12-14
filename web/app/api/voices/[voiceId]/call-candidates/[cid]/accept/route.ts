import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; cid: string }> };

// POST {transcript?}: add the candidate as a normal recording of the voice.
export async function POST(req: Request, ctx: Ctx) {
  const p = await ctx.params;
  const voice = safeSegment(p.voiceId);
  const cid = safeSegment(p.cid);
  if (!voice || !cid) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/call-candidates/${cid}/accept`, { method: "POST" });
}
