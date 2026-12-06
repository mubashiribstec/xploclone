import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ voiceId: string; promptId: string }> };
const MAX_TAKE_BYTES = 40 * 1024 * 1024; // same cap as api/takes.py

async function ids(ctx: Ctx) {
  const p = await ctx.params;
  return [safeSegment(p.voiceId), safeSegment(p.promptId)] as const;
}

// PUT: save (or replace) the take for one prompt — the raw recording.
export async function PUT(req: Request, ctx: Ctx) {
  const [voice, prompt] = await ids(ctx);
  if (!voice || !prompt) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/takes/${prompt}`, {
    method: "PUT",
    uploadMaxBytes: MAX_TAKE_BYTES,
    perMin: 60,
  });
}

export async function DELETE(req: Request, ctx: Ctx) {
  const [voice, prompt] = await ids(ctx);
  if (!voice || !prompt) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/voices/${voice}/takes/${prompt}`, { method: "DELETE" });
}
