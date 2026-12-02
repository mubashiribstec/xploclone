import { NextResponse } from "next/server";
import { allowSession, requireWebSession } from "@/lib/web-rate-limit";

// Shared server-side proxy for the owner-only API routes (voice clips,
// library). Every call needs the owner web session, is rate-limited per
// session, and adds the API key server-side — it never reaches the browser.
const API_URL = process.env.XPLOCLONE_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.XPLOCLONE_API_KEY ?? "";

type Options = { method?: "GET" | "POST" | "PATCH" | "DELETE"; audio?: boolean; perMin?: number };

export async function proxyToApi(req: Request, path: string, opts: Options = {}) {
  const session = requireWebSession(req);
  if (!session.ok) {
    return NextResponse.json({ detail: "Web login required." }, { status: session.status });
  }
  const limited = allowSession(`proxy:${session.session}`, opts.perMin ?? 240);
  if (!limited.allowed) {
    return NextResponse.json(
      { detail: { code: "rate_limited", message: "Too many requests — wait a minute." } },
      { status: 429, headers: { "Retry-After": String(limited.retryAfter) } },
    );
  }
  const method = opts.method ?? "GET";
  const hasBody = method === "POST" || method === "PATCH";
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${API_KEY}`,
        ...(hasBody ? { "Content-Type": "application/json" } : {}),
      },
      body: hasBody ? await req.text() : undefined,
      // Library / clip calls are quick: 60 s, and stop when the browser
      // goes away (audit P2: no explicit timeout before).
      signal: AbortSignal.any([AbortSignal.timeout(60_000), req.signal]),
    });
  } catch {
    return NextResponse.json(
      { detail: { code: "api_unavailable", message: "API unavailable." } },
      { status: 502 },
    );
  }
  if (opts.audio && res.ok) {
    return new NextResponse(await res.arrayBuffer(), {
      status: 200,
      headers: { "Content-Type": "audio/wav", "Cache-Control": "private, max-age=300" },
    });
  }
  const data = await res.json().catch(() => ({ detail: { code: "api_error", message: `API error ${res.status}` } }));
  return NextResponse.json(data, { status: res.status });
}

// Path segments come from the URL: only allow the characters our ids use.
export function safeSegment(value: string): string | null {
  return /^[A-Za-z0-9-]{1,64}$/.test(value) ? value : null;
}
