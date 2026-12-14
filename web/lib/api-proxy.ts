import { NextResponse } from "next/server";
import { readBodyCapped, requestApi } from "@/lib/api-request";
import { allowSession, identityHeaders, requireWebSession } from "@/lib/web-rate-limit";
import { webLog } from "@/lib/server-log";

// Shared server-side proxy for the logged-in API routes (voices, clips,
// recordings, library, logins). Every call needs a web session, is
// rate-limited per session, adds the API key server-side (it never reaches
// the browser) and tells the API who is logged in (X-XploClone-User/Role,
// enforced in api/access.py: a voice is used only by its owner).
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";

type Options = {
  method?: "GET" | "POST" | "PATCH" | "DELETE" | "PUT";
  /** Response is audio/wav (or another binary type, passed through). */
  audio?: boolean;
  binary?: boolean;
  /** Request body is a raw recording (PUT), capped at this many bytes. */
  uploadMaxBytes?: number;
  timeoutMs?: number;
  perMin?: number;
};

export async function proxyToApi(req: Request, path: string, opts: Options = {}) {
  const session = requireWebSession(req);
  if (!session.ok) {
    return NextResponse.json({ detail: "Web login required." }, { status: session.status });
  }
  // One bucket per (method, API area, limit): before 2026-12-03 all
  // proxy calls shared one bucket, so a route with a low limit (10/min)
  // refused after any 10 other calls — found in the Record-page e2e test.
  const perMin = opts.perMin ?? 240;
  const route = path.split("?")[0].split("/").slice(0, 3).join("/"); // e.g. /v1/voices
  const method = opts.method ?? "GET";
  const limited = allowSession(`proxy:${method}:${route}:${perMin}:${session.session}`, perMin);
  if (!limited.allowed) {
    return NextResponse.json(
      { detail: { code: "rate_limited", message: "Too many requests — wait a minute." } },
      { status: 429, headers: { "Retry-After": String(limited.retryAfter) } },
    );
  }
  const headers: Record<string, string> = {
    Authorization: `Bearer ${API_KEY}`,
    ...identityHeaders(session.user),
  };

  if (opts.uploadMaxBytes) {
    // Raw recording upload: capped while reading, sent with node:http
    // (long conversions on a slow CPU outlive fetch's header timeout).
    const body = await readBodyCapped(req, opts.uploadMaxBytes);
    if (body === null) {
      return NextResponse.json(
        { detail: { code: "too_large", message: "The recording is too large." } },
        { status: 413 },
      );
    }
    headers["Content-Type"] = req.headers.get("content-type") ?? "application/octet-stream";
    headers["X-Own-Voice-Confirmed"] = req.headers.get("x-own-voice-confirmed") ?? "";
    try {
      const res = await requestApi("PUT", `${API_URL}${path}`, headers, body, opts.timeoutMs ?? 300_000, req.signal);
      let data: unknown;
      try {
        data = JSON.parse(res.body.toString("utf8"));
      } catch {
        data = { detail: { code: "api_error", message: `API error ${res.status}` } };
      }
      return NextResponse.json(data, { status: res.status });
    } catch {
      return NextResponse.json(
        { detail: { code: "api_unavailable", message: "API unavailable or timed out." } },
        { status: 502 },
      );
    }
  }

  const hasBody = method === "POST" || method === "PATCH";
  if (hasBody) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: hasBody ? await req.text() : undefined,
      // Quick calls: 60 s by default, and stop when the browser goes away.
      signal: AbortSignal.any([AbortSignal.timeout(opts.timeoutMs ?? 60_000), req.signal]),
    });
  } catch {
    if (!req.signal.aborted) webLog("api unavailable", { path: path.split("?")[0] }, "ERROR");
    return NextResponse.json(
      { detail: { code: "api_unavailable", message: "API unavailable." } },
      { status: 502 },
    );
  }
  if ((opts.audio || opts.binary) && res.ok) {
    const out: Record<string, string> = {
      "Content-Type": opts.audio ? "audio/wav" : (res.headers.get("content-type") ?? "application/octet-stream"),
      "Cache-Control": "private, no-store",
    };
    const disposition = res.headers.get("content-disposition");
    if (disposition) out["Content-Disposition"] = disposition;
    return new NextResponse(await res.arrayBuffer(), { status: 200, headers: out });
  }
  const data = await res.json().catch(() => ({ detail: { code: "api_error", message: `API error ${res.status}` } }));
  return NextResponse.json(data, { status: res.status });
}

// Path segments come from the URL: only allow the characters our ids use.
export function safeSegment(value: string): string | null {
  return /^[A-Za-z0-9._-]{1,64}$/.test(value) ? value : null;
}
