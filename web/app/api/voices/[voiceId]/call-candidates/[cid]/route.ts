import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; cid: string }> };

// DELETE: throw a candidate away.
export async function DELETE(req: Request, ctx: Ctx) {
  const p = await ctx.params;
  const voice = safeSegment(p.voiceId);
  const cid = safeSegment(p.cid);
  if (!voice || !cid) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/call-candidates/${cid}`, { method: "DELETE" });
}
