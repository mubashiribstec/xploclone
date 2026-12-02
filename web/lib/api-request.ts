import http from "node:http";
import https from "node:https";

// POST to the XploClone API with a long timeout. Node's built-in fetch gives
// up after 300 s without response headers (undici headersTimeout); Urdu on a
// small CPU VM can take longer than that for one request, so the TTS proxy
// uses a plain node:http request instead (2026-12-02).
export const API_TIMEOUT_MS = 35 * 60 * 1000; // > API's XPLOCLONE_URDU_TIMEOUT_S (30 min)

export type ApiResponse = { status: number; headers: http.IncomingHttpHeaders; body: Buffer };

export function postToApi(
  url: string,
  headers: Record<string, string>,
  body: string,
  timeoutMs = API_TIMEOUT_MS,
  signal?: AbortSignal,
): Promise<ApiResponse> {
  const target = new URL(url);
  const client = target.protocol === "https:" ? https : http;
  return new Promise((resolve, reject) => {
    const req = client.request(
      target,
      { method: "POST", headers: { ...headers, "Content-Length": Buffer.byteLength(body) } },
      (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (c: Buffer) => chunks.push(c));
        res.on("end", () =>
          resolve({ status: res.statusCode ?? 502, headers: res.headers, body: Buffer.concat(chunks) }),
        );
        res.on("error", reject);
      },
    );
    req.setTimeout(timeoutMs, () => req.destroy(new Error("API request timed out")));
    // The browser went away (reload, closed tab): drop the API request too,
    // so the API stops synthesising for nobody and frees its only slot.
    if (signal) {
      if (signal.aborted) req.destroy(new Error("client disconnected"));
      signal.addEventListener("abort", () => req.destroy(new Error("client disconnected")), {
        once: true,
      });
    }
    req.on("error", reject);
    req.end(body);
  });
}
