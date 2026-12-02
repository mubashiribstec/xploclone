import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ itemId: string }> };

// GET: the generated WAV (play or download).
export async function GET(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).itemId);
  if (!id) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/library/${id}/audio`, { audio: true });
}
