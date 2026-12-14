import { NextResponse } from "next/server";
import { streamFromApi } from "@/lib/api-request";
import { allowSession, identityHeaders, requireWebSession } from "@/lib/web-rate-limit";
import { webLog } from "@/lib/server-log";
import { ttsForward } from "@/lib/tts-forward";

// POST /api/tts/stream — "Play while it generates" (2026-12-14, audit
// P2-11). Asks the API for raw PCM16 sentence by sentence and passes each
// sentence to the browser as soon as it arrives (no buffering here). A
// failure mid-stream reaches the browser as a broken stream, never as a
// shorter but complete answer (lib/api-request.ts streamFromApi).
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";
const PASS = [
  "X-XploClone-Voice", "X-XploClone-Chars", "X-XploClone-Engine", "X-XploClone-Preset",
  "X-Watermark", "X-Cache", "X-Job-Id", "X-Streaming", "X-Library-Id", "X-Take",
];

export async function POST(req: Request) {
  const session = requireWebSession(req);
  if (!session.ok) {
    return NextResponse.json({ detail: "Web login required." }, { status: session.status });
  }
  const limited = allowSession(session.session);
  if (!limited.allowed) {
    return NextResponse.json(
      { detail: "Web rate limit exceeded (60 req/min per session)." },
      { status: 429, headers: { "Retry-After": String(limited.retryAfter) } },
    );
  }
  const body = await req.json().catch(() => null);
  if (!body || typeof body.voice_id !== "string" || typeof body.text !== "string") {
    return NextResponse.json({ detail: "voice_id and text are required." }, { status: 400 });
  }
  const forward = ttsForward(body, "pcm16");
  let res;
  try {
    res = await streamFromApi(
      `${API_URL}/v1/tts`,
      { "Content-Type": "application/json", Authorization: `Bearer ${API_KEY}`, ...identityHeaders(session.user) },
      JSON.stringify(forward),
      req.signal,
    );
  } catch {
    webLog("tts stream proxy error", { username: session.user.username, job_id: forward.job_id ?? null }, "ERROR");
    return NextResponse.json({ detail: "API unavailable or timed out." }, { status: 502 });
  }
  if (!("stream" in res)) {
    let detail: unknown;
    try {
      detail = JSON.parse(res.body.toString("utf8"));
    } catch {
      detail = { detail: `API error ${res.status}` };
    }
    return NextResponse.json(detail, { status: res.status });
  }
  const headers: Record<string, string> = { "Content-Type": "audio/L16; rate=24000", "Cache-Control": "no-store" };
  for (const name of PASS) {
    const v = res.headers[name.toLowerCase()];
    if (v) headers[name] = Array.isArray(v) ? v.join(", ") : v;
  }
  return new Response(res.stream, { status: 200, headers });
}
