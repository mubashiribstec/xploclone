// Audit P2-11 + P1-8 (2026-12-14): the streaming proxy passes chunks through
// as they arrive, and a stream the API breaks off is an ERROR in the browser,
// never a shorter answer that looks complete. Run: npm test.
import assert from "node:assert/strict";
import http from "node:http";
import { test } from "node:test";

const { streamFromApi } = await import("../lib/api-request.ts");

function server(handler) {
  return new Promise((resolve) => {
    const s = http.createServer(handler);
    s.listen(0, "127.0.0.1", () => resolve({ s, url: `http://127.0.0.1:${s.address().port}/v1/tts` }));
  });
}

async function readAll(stream) {
  const reader = stream.getReader();
  const times = [];
  let bytes = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return { bytes, times };
    bytes += value.length;
    times.push(Date.now());
  }
}

test("chunks arrive as the API sends them (not buffered)", async () => {
  const { s, url } = await server((req, res) => {
    req.resume();
    res.writeHead(200, { "Content-Type": "audio/L16" });
    res.write(Buffer.alloc(4800));
    setTimeout(() => res.end(Buffer.alloc(4800)), 400);
  });
  const t0 = Date.now();
  const r = await streamFromApi(url, {}, "{}");
  assert.equal(r.status, 200);
  const { bytes, times } = await readAll(r.stream);
  assert.equal(bytes, 9600);
  assert.ok(times[0] - t0 < 300, `first chunk after ${times[0] - t0} ms`);
  s.close();
});

test("a stream broken off by the API is an error, not a short answer", async () => {
  const { s, url } = await server((req, res) => {
    req.resume();
    res.writeHead(200, { "Content-Type": "audio/L16" }); // chunked
    res.write(Buffer.alloc(4800));
    setTimeout(() => res.socket.destroy(), 100); // no final zero-length chunk
  });
  const r = await streamFromApi(url, {}, "{}");
  await assert.rejects(readAll(r.stream));
  s.close();
});

test("an API error is passed back as its JSON", async () => {
  const { s, url } = await server((req, res) => {
    req.resume();
    res.writeHead(409, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ detail: { code: "cancelled" } }));
  });
  const r = await streamFromApi(url, {}, "{}");
  assert.equal(r.status, 409);
  assert.equal(JSON.parse(r.body.toString()).detail.code, "cancelled");
  s.close();
});
