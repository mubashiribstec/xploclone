import { proxyToApi } from "@/lib/api-proxy";

// GET ?voice_id=&limit=&offset= : generated audio kept on the server.
export async function GET(req: Request) {
  const q = new URL(req.url).searchParams;
  const params = new URLSearchParams();
  const voice = q.get("voice_id");
  if (voice && /^[a-z-]{1,32}$/.test(voice)) params.set("voice_id", voice);
  params.set("limit", String(Math.min(200, Math.max(1, Number(q.get("limit")) || 50))));
  params.set("offset", String(Math.max(0, Number(q.get("offset")) || 0)));
  return proxyToApi(req, `/v1/library?${params.toString()}`);
}
