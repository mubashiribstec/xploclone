import { NextResponse } from "next/server";
import { allowSession, requireWebSession } from "@/lib/web-rate-limit";

// PUT /api/voices/<voice_id>/reference — owner uploads a recording of their
// OWN voice as the reference clip of an English voice (design change
// 2026-12-02; guards in api/reference_upload.py). Requires the owner web
// session; the API key is added server-side and never reaches the browser.
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";
const MAX_BYTES = 25 * 1024 * 1024; // same cap as the API

export async function PUT(req: Request, ctx: { params: Promise<{ voiceId: string }> }) {
  const session = requireWebSession(req);
  if (!session.ok) {
    return NextResponse.json({ detail: "Web login required." }, { status: session.status });
  }
  const limited = allowSession(`upload:${session.session}`, 10);
  if (!limited.allowed) {
    return NextResponse.json(
      { detail: { code: "rate_limited", message: "Too many uploads — wait a minute." } },
      { status: 429, headers: { "Retry-After": String(limited.retryAfter) } },
    );
  }
  const { voiceId } = await ctx.params;
  const declared = Number(req.headers.get("content-length") ?? "0");
  if (declared > MAX_BYTES) {
    return NextResponse.json(
      { detail: { code: "too_large", message: "Recording is over 25 MB." } },
      { status: 413 },
    );
  }
  const body = await req.arrayBuffer();
  if (body.byteLength > MAX_BYTES) {
    return NextResponse.json(
      { detail: { code: "too_large", message: "Recording is over 25 MB." } },
      { status: 413 },
    );
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}/v1/voices/${encodeURIComponent(voiceId)}/reference`, {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${API_KEY}`,
        "Content-Type": req.headers.get("content-type") ?? "application/octet-stream",
        "X-Own-Voice-Confirmed": req.headers.get("x-own-voice-confirmed") ?? "",
        "X-Upload-Filename": req.headers.get("x-upload-filename") ?? "",
        // Urdu: what is said in the clip (URL-encoded; any language).
        "X-Reference-Transcript": req.headers.get("x-reference-transcript") ?? "",
      },
      body,
    });
  } catch {
    return NextResponse.json(
      { detail: { code: "api_unavailable", message: "API unavailable." } },
      { status: 502 },
    );
  }
  const data = await res.json().catch(() => ({ detail: { code: "api_error", message: `API error ${res.status}` } }));
  return NextResponse.json(data, { status: res.status });
}
