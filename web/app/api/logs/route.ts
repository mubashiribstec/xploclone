import { proxyToApi } from "@/lib/api-proxy";

// GET: log lines for the Logs page (owner only — the API checks).
const KEYS = ["service", "level", "job_id", "q", "limit", "health"];

export async function GET(req: Request) {
  const src = new URL(req.url).searchParams;
  const qs = new URLSearchParams();
  for (const k of KEYS) {
    const v = src.get(k);
    if (v) qs.set(k, v.slice(0, 200));
  }
  return proxyToApi(req, `/v1/logs?${qs.toString()}`, { perMin: 120 });
}
