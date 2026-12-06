import { NextResponse } from "next/server";
import { readBodyCapped, requestApi } from "@/lib/api-request";
import { allowSession, identityHeaders, requireWebSession } from "@/lib/web-rate-limit";

// PUT /api/voices/<voice_id>/reference — owner uploads a recording of their
// OWN voice as the reference clip of an English voice (design change
// 2026-12-02; guards in api/reference_upload.py). Requires the owner web
// session; the API key is added server-side and never reaches the browser.
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";
const MAX_BYTES = 25 * 1024 * 1024; // same cap as the API
// Conversion + clip selection on a slow CPU can take minutes; Node's fetch
// would give up at 300 s without headers (audit P2). 10 minutes, then 502.
const UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;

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
  // Counted while reading: a chunked upload has no Content-Length (audit P2).
  const body = await readBodyCapped(req, MAX_BYTES);
  if (body === null) {
    return NextResponse.json(
      { detail: { code: "too_large", message: "Recording is over 25 MB." } },
      { status: 413 },
    );
  }
  let res;
  try {
    res = await requestApi(
      "PUT",
      `${API_URL}/v1/voices/${encodeURIComponent(voiceId)}/reference`,
      {
        Authorization: `Bearer ${API_KEY}`,
        ...identityHeaders(session.user),
        "Content-Type": req.headers.get("content-type") ?? "application/octet-stream",
        "X-Own-Voice-Confirmed": req.headers.get("x-own-voice-confirmed") ?? "",
        "X-Upload-Filename": req.headers.get("x-upload-filename") ?? "",
        // Urdu: what is said in the clip (URL-encoded; any language).
        "X-Reference-Transcript": req.headers.get("x-reference-transcript") ?? "",
      },
      body,
      UPLOAD_TIMEOUT_MS,
      req.signal,
    );
  } catch {
    return NextResponse.json(
      { detail: { code: "api_unavailable", message: "API unavailable or timed out." } },
      { status: 502 },
    );
  }
  let data: unknown;
  try {
    data = JSON.parse(res.body.toString("utf8"));
  } catch {
    data = { detail: { code: "api_error", message: `API error ${res.status}` } };
  }
  return NextResponse.json(data, { status: res.status });
}
