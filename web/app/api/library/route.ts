import { proxyToApi } from "@/lib/api-proxy";

// GET ?voice_id=&q=&rating=&limit=&offset= : generated audio kept on the server.
export async function GET(req: Request) {
  const q = new URL(req.url).searchParams;
  const params = new URLSearchParams();
  const voice = q.get("voice_id");
  if (voice && /^[a-z0-9-]{1,40}$/.test(voice)) params.set("voice_id", voice);
  params.set("limit", String(Math.min(200, Math.max(1, Number(q.get("limit")) || 50))));
  params.set("offset", String(Math.max(0, Number(q.get("offset")) || 0)));
  const words = q.get("q")?.trim().slice(0, 200);
  if (words) params.set("q", words);
  if (["-1", "0", "1"].includes(q.get("rating") ?? "")) params.set("rating", String(q.get("rating")));
  return proxyToApi(req, `/v1/library?${params.toString()}`);
}
