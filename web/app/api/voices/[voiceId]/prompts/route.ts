import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string }> };

// GET: what to read on the Record page (consent first), with each take.
export async function GET(req: Request, ctx: Ctx) {
  const voice = safeSegment((await ctx.params).voiceId);
  if (!voice) return NextResponse.json({ detail: "Bad voice id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/prompts`);
}
