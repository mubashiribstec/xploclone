import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string }> };

// GET: every take + metadata.csv as a zip (the training set for a fine-tune).
export async function GET(req: Request, ctx: Ctx) {
  const voice = safeSegment((await ctx.params).voiceId);
  if (!voice) return NextResponse.json({ detail: "Bad voice id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/takes/export`, {
    binary: true,
    timeoutMs: 300_000,
    perMin: 6,
  });
}
