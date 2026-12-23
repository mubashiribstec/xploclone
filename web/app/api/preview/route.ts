import { proxyToApi } from "@/lib/api-proxy";

// POST {voice_id, text}: the exact words the engine will be given. No audio.
export const POST = (req: Request) => proxyToApi(req, "/v1/text/preview", { method: "POST", perMin: 120 });
