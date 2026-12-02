import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; clipId: string }> };

// DELETE: remove one recording; the reference is rebuilt from the rest.
export async function DELETE(req: Request, ctx: Ctx) {
  const p = await ctx.params;
  const voice = safeSegment(p.voiceId);
  const clip = safeSegment(p.clipId);
  if (!voice || !clip) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/clips/${clip}`, { method: "DELETE" });
}
