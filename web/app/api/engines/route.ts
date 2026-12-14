import { proxyToApi } from "@/lib/api-proxy";

// GET: every engine this build knows — installed here or not, its state,
// licence, watermark and measured cost. Never loads an engine.
export async function GET(req: Request) {
  return proxyToApi(req, "/v1/engines", { method: "GET", perMin: 60 });
}
