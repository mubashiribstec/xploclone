import { proxyToApi } from "@/lib/api-proxy";

// How names and words are said, per login (api/lexicon.py).
export const GET = (req: Request) => proxyToApi(req, "/v1/pronunciation");
export const PUT = (req: Request) => proxyToApi(req, "/v1/pronunciation", { method: "PUT" });
