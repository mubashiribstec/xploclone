import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string }> };

// DELETE: remove a voice and everything recorded or generated with it.
export async function DELETE(req: Request, ctx: Ctx) {
  const voice = safeSegment((await ctx.params).voiceId);
  if (!voice) return NextResponse.json({ detail: "Bad voice id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}`, { method: "DELETE", perMin: 20 });
}
