import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ jobId: string }> };

// GET: the finished audio of a job, for a page that reloaded while it ran.
export async function GET(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).jobId);
  if (!id) return NextResponse.json({ detail: "Bad job id." }, { status: 400 });
  return proxyToApi(req, `/v1/jobs/${id}/audio`, { audio: true });
}
