import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; cid: string }> };

// GET: listen to a candidate before deciding.
export async function GET(req: Request, ctx: Ctx) {
  const p = await ctx.params;
  const voice = safeSegment(p.voiceId);
  const cid = safeSegment(p.cid);
  if (!voice || !cid) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/call-candidates/${cid}/audio`, { audio: true });
}
