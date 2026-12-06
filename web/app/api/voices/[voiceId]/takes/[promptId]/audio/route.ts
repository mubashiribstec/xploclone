import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; promptId: string }> };

// GET: listen to a saved take.
export async function GET(req: Request, ctx: Ctx) {
  const p = await ctx.params;
  const voice = safeSegment(p.voiceId);
  const prompt = safeSegment(p.promptId);
  if (!voice || !prompt) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/takes/${prompt}/audio`, { audio: true });
}
