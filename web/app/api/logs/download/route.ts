import { proxyToApi } from "@/lib/api-proxy";

// GET: one day's log file of one service (owner only — the API checks).
export async function GET(req: Request) {
  const src = new URL(req.url).searchParams;
  const qs = new URLSearchParams();
  const service = src.get("service");
  const day = src.get("day");
  if (service) qs.set("service", service.slice(0, 10));
  if (day) qs.set("day", day.slice(0, 10));
  return proxyToApi(req, `/v1/logs/download?${qs.toString()}`, { binary: true, perMin: 20 });
}
