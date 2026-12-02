import { proxyToApi } from "@/lib/api-proxy";

// GET: likes / dislikes per voice and preset.
export async function GET(req: Request) {
  return proxyToApi(req, "/v1/library/summary");
}
