import http from "node:http";
import https from "node:https";

// POST to the XploClone API with a long timeout. Node's built-in fetch gives
// up after 300 s without response headers (undici headersTimeout); Urdu on a
// small CPU VM can take longer than that for one request, so the TTS proxy
// uses a plain node:http request instead (2026-12-02).
export const API_TIMEOUT_MS = 35 * 60 * 1000; // > API's XPLOCLONE_URDU_TIMEOUT_S (30 min)

// The API's answer is buffered (a WAV needs its full header anyway); cap it
// so a bad upstream cannot fill the web container's memory (audit P2).
// 5,000 chars of speech is ~6 minutes = ~17 MB of 24 kHz 16-bit WAV.
export const MAX_RESPONSE_BYTES = 64 * 1024 * 1024;

export type ApiResponse = { status: number; headers: http.IncomingHttpHeaders; body: Buffer };

export function postToApi(
  url: string,
  headers: Record<string, string>,
  body: string,
  timeoutMs = API_TIMEOUT_MS,
  signal?: AbortSignal,
): Promise<ApiResponse> {
  return requestApi("POST", url, headers, body, timeoutMs, signal);
}

export function requestApi(
  method: "POST" | "PUT",
  url: string,
  headers: Record<string, string>,
  body: string | Buffer,
  timeoutMs = API_TIMEOUT_MS,
  signal?: AbortSignal,
  maxBytes = MAX_RESPONSE_BYTES,
): Promise<ApiResponse> {
  const target = new URL(url);
  const client = target.protocol === "https:" ? https : http;
  return new Promise((resolve, reject) => {
    const req = client.request(
      target,
      { method, headers: { ...headers, "Content-Length": Buffer.byteLength(body) } },
      (res) => {
        const chunks: Buffer[] = [];
        let size = 0;
        res.on("data", (c: Buffer) => {
          size += c.length;
          if (size > maxBytes) {
            req.destroy(new Error("API response too large"));
            return;
          }
          chunks.push(c);
        });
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

/** Read a request body, refusing more than maxBytes WITHOUT buffering it all
 * first (a chunked upload has no Content-Length to check up front). */
export async function readBodyCapped(req: Request, maxBytes: number): Promise<Buffer | null> {
  if (!req.body) return Buffer.alloc(0);
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > maxBytes) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks);
}

export type ApiStream =
  | { status: 200; headers: http.IncomingHttpHeaders; stream: ReadableStream<Uint8Array> }
  | { status: number; headers: http.IncomingHttpHeaders; body: Buffer };

/** POST and pass the API's answer through AS IT ARRIVES (2026-12-14, audit
 * P2-11: the proxy used to buffer the whole answer, so per-sentence
 * streaming never reached the browser). A 200 becomes a ReadableStream; if
 * the API ends the transfer incompletely (a failure mid-stream, audit P1-8)
 * the stream ERRORS — the browser sees a failed read, never a short but
 * "complete" answer. Any other status is buffered (it is a small JSON). */
export function streamFromApi(
  url: string,
  headers: Record<string, string>,
  body: string,
  signal?: AbortSignal,
  timeoutMs = API_TIMEOUT_MS,
): Promise<ApiStream> {
  const target = new URL(url);
  const client = target.protocol === "https:" ? https : http;
  return new Promise((resolve, reject) => {
    const req = client.request(
      target,
      { method: "POST", headers: { ...headers, "Content-Length": Buffer.byteLength(body) } },
      (res) => {
        if (res.statusCode !== 200) {
          const chunks: Buffer[] = [];
          res.on("data", (c: Buffer) => chunks.push(c));
          res.on("end", () =>
            resolve({ status: res.statusCode ?? 502, headers: res.headers, body: Buffer.concat(chunks) }),
          );
          res.on("error", reject);
          return;
        }
        let finished = false;
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            res.on("data", (c: Buffer) => controller.enqueue(new Uint8Array(c)));
            res.on("end", () => {
              finished = true;
              if (res.complete) controller.close();
              else controller.error(new Error("API stream ended incomplete"));
            });
            res.on("aborted", () => {
              if (!finished) controller.error(new Error("API stream aborted"));
            });
            res.on("error", (e) => {
              if (!finished) controller.error(e);
            });
          },
          cancel() {
            // The browser stopped reading: stop the API too (frees its slot).
            req.destroy(new Error("client disconnected"));
          },
        });
        resolve({ status: 200, headers: res.headers, stream });
      },
    );
    req.setTimeout(timeoutMs, () => req.destroy(new Error("API request timed out")));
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
