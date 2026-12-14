import { NextResponse } from "next/server";
import { postToApi } from "@/lib/api-request";
import { allowSession, identityHeaders, requireWebSession } from "@/lib/web-rate-limit";
import { webLog } from "@/lib/server-log";

// Server-side proxy: the browser never talks to the GPU server and the
// API key never ships to the browser. Both values come from the server
// environment only. Requires a valid owner web session (M1) and is
// rate-limited per session, not just per shared server key.
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";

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
  // Forward prosody fields when present (validated server-side by the
  // API: unknown preset -> 400, out-of-range knob -> 422). Only known
  // fields are forwarded — nothing else from the browser reaches the API.
  const forward: Record<string, unknown> = {
    voice_id: body.voice_id,
    text: body.text,
    format: "wav",
  };
  for (const key of ["preset", "style", "exaggeration", "cfg_weight", "temperature", "top_p", "repetition_penalty", "take"]) {
    if (body[key] !== undefined) forward[key] = body[key];
  }
  // Portal job id (2026-12-07): the page polls /api/jobs/<id> for progress
  // and can cancel. If this browser request goes away (reload), the job
  // keeps running for the page that comes back; nobody polling stops it.
  if (typeof body.job_id === "string" && /^[0-9a-fA-F-]{8,64}$/.test(body.job_id)) {
    forward.job_id = body.job_id;
  }
  // Engine for this one job (2026-12-07). The API checks it (unknown, wrong
  // language or not installed -> 400) and never swaps it for another.
  if (typeof body.engine === "string" && /^[a-z0-9.-]{1,40}$/.test(body.engine)) {
    forward.engine = body.engine;
  }
  let res;
  try {
    res = await postToApi(
      `${API_URL}/v1/tts`,
      {
        "Content-Type": "application/json",
        Authorization: `Bearer ${API_KEY}`,
        ...identityHeaders(session.user),
      },
      JSON.stringify(forward),
      undefined,
      req.signal,
    );
  } catch {
    // Also when the browser left (reload / closed tab): a portal job keeps
    // running in the API for the page that comes back to poll it.
    webLog(
      req.signal.aborted ? "tts request left by the browser" : "tts proxy error",
      { username: session.user.username, job_id: forward.job_id ?? null },
      req.signal.aborted ? "INFO" : "ERROR",
    );
    return NextResponse.json({ detail: "API unavailable or timed out." }, { status: 502 });
  }
  if (res.status !== 200) {
    webLog("tts not ok", { username: session.user.username, job_id: forward.job_id ?? null, status: res.status }, "WARNING");
    let detail: unknown;
    try {
      detail = JSON.parse(res.body.toString("utf8"));
    } catch {
      detail = { detail: `API error ${res.status}` };
    }
    return NextResponse.json(detail, { status: res.status });
  }
  const h = (name: string) => {
    const v = res.headers[name.toLowerCase()];
    return Array.isArray(v) ? v.join(", ") : (v ?? "");
  };
  return new NextResponse(new Uint8Array(res.body), {
    status: 200,
    headers: {
      "Content-Type": "audio/wav",
      "X-XploClone-Voice": h("X-XploClone-Voice"),
      "X-XploClone-Chars": h("X-XploClone-Chars"),
      "X-XploClone-Latency-Ms": h("X-XploClone-Latency-Ms"),
      "X-XploClone-Preset": h("X-XploClone-Preset"),
      "X-Watermark": h("X-Watermark"),
      "X-Cache": h("X-Cache"),
      "X-Take": h("X-Take"),
      "X-Library-Id": h("X-Library-Id"),
      "X-Job-Id": h("X-Job-Id"),
      "X-XploClone-Engine": h("X-XploClone-Engine"),
    },
  });
}
