import { proxyToApi } from "@/lib/api-proxy";

// POST: restart the Urdu engine (owner only). The engine exits and Docker
// starts the same container again — no Docker socket, no kill.
export async function POST(req: Request) {
  return proxyToApi(req, "/v1/engines/urdu/restart", { method: "POST", perMin: 4 });
}
