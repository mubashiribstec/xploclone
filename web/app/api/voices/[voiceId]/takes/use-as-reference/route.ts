import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string }> };

// POST: join the cleanest takes into one recording that becomes the voice.
export async function POST(req: Request, ctx: Ctx) {
  const voice = safeSegment((await ctx.params).voiceId);
  if (!voice) return NextResponse.json({ detail: "Bad voice id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/takes/use-as-reference`, {
    method: "POST",
    timeoutMs: 300_000,
    perMin: 10,
  });
}
