import { proxyToApi } from "@/lib/api-proxy";

// POST: free the Qwen3-TTS memory now (owner only). The next Qwen job
// loads it again (~30 s).
export async function POST(req: Request) {
  return proxyToApi(req, "/v1/engines/qwen/unload", { method: "POST", perMin: 6 });
}
