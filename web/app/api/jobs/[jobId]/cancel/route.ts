import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ jobId: string }> };

// POST: stop this one job (inside the running model call too).
export async function POST(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).jobId);
  if (!id) return NextResponse.json({ detail: "Bad job id." }, { status: 400 });
  return proxyToApi(req, `/v1/jobs/${id}/cancel`, { method: "POST", perMin: 30 });
}
