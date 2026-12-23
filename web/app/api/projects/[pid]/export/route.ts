import { proxyToApi, safeSegment } from "@/lib/api-proxy";
import { NextResponse } from "next/server";

type Ctx = { params: Promise<{ pid: string }> };

// GET ?format=wav|mp3|srt: the whole script as one file. 409 with the
// paragraph numbers while a part is missing — never a file with a hole.
export async function GET(req: Request, ctx: Ctx) {
  const pid = safeSegment((await ctx.params).pid);
  const format = new URL(req.url).searchParams.get("format") ?? "wav";
  if (!pid || !["wav", "mp3", "srt"].includes(format)) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/projects/${pid}/export?format=${format}`, { binary: true, timeoutMs: 300_000 });
}
