import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ itemId: string }> };

// GET: the generated WAV (play or download), or ?format=mp3.
export async function GET(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).itemId);
  if (!id) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  const mp3 = new URL(req.url).searchParams.get("format") === "mp3";
  return proxyToApi(req, `/v1/library/${id}/audio${mp3 ? "?format=mp3" : ""}`, { audio: true });
}
