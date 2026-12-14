import { appendFileSync, mkdirSync, readdirSync, unlinkSync } from "node:fs";
import { join } from "node:path";

// Web server log for the portal's Logs page (2026-12-07). JSON lines, one
// file per UTC day (web-YYYY-MM-DD.jsonl), 7 days kept, in
// XPLOCLONE_WEB_LOG_DIR (a Docker volume the API reads read-only). Without
// that variable it only prints to stdout. Never log passwords, session
// tokens, API keys, text or audio — only what happened and to whom.

const KEEP_DAYS = 7;
let lastDay = "";

type Level = "INFO" | "WARNING" | "ERROR";

function dir(): string {
  return (process.env.XPLOCLONE_WEB_LOG_DIR ?? "").trim();
}

function prune(folder: string, now: Date): void {
  const cutoff = new Date(now.getTime() - KEEP_DAYS * 86_400_000).toISOString().slice(0, 10);
  try {
    for (const name of readdirSync(folder)) {
      const m = /^web-(\d{4}-\d{2}-\d{2})\.jsonl$/.exec(name);
      if (m && m[1] < cutoff) unlinkSync(join(folder, name));
    }
  } catch {}
}

export function webLog(msg: string, fields: Record<string, unknown> = {}, level: Level = "INFO"): void {
  const now = new Date();
  const line = JSON.stringify({ ts: now.toISOString(), level, logger: "xploclone.web", service: "web", msg, ...fields });
  console.log(line);
  const folder = dir();
  if (!folder) return;
  const day = now.toISOString().slice(0, 10);
  try {
    if (day !== lastDay) {
      mkdirSync(folder, { recursive: true });
      prune(folder, now);
      lastDay = day;
    }
    appendFileSync(join(folder, `web-${day}.jsonl`), line + "\n");
  } catch {
    // Logging must never break a request.
  }
}
