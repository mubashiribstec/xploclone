import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string }> };

// POST {mode: "auto"} or {mode: "pinned", clip_id}: which recording is used.
export async function POST(req: Request, ctx: Ctx) {
  const voice = safeSegment((await ctx.params).voiceId);
  if (!voice) return NextResponse.json({ detail: "Bad voice id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/selection`, { method: "POST" });
}
