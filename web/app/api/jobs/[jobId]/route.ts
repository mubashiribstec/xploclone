import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ jobId: string }> };

// GET: live progress of one job (stage, part N of M, %, ETA, queue).
// Polled every 2 s by the Generate page; polling keeps the job alive.
export async function GET(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).jobId);
  if (!id) return NextResponse.json({ detail: "Bad job id." }, { status: 400 });
  return proxyToApi(req, `/v1/jobs/${id}`, { perMin: 120 });
}
