"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// Logs page (owner only, 2026-12-07): the API, Urdu engine and web logs,
// read through the API from per-service log volumes (no Docker socket).
// Per-job lines carry the job_id shown on the Generate page.

type Line = { ts?: string; level?: string; msg?: string; job_id?: string; [k: string]: unknown };
const SERVICES = [
  { id: "api", label: "API (8000)" },
  { id: "urdu", label: "Urdu (8001)" },
  { id: "qwen", label: "Qwen (8002)" },
  { id: "web", label: "Web (3000)" },
] as const;
const HIDE = new Set(["ts", "level", "msg", "logger", "service"]);

function levelTone(level?: string): string {
  if (level === "ERROR" || level === "CRITICAL") return "text-red-700";
  if (level === "WARNING") return "text-amber-700";
  return "text-zinc-800";
}

export default function LogsPage() {
  const [service, setService] = useState<(typeof SERVICES)[number]["id"]>("api");
  const [level, setLevel] = useState("");
  const [jobId, setJobId] = useState("");
  const [query, setQuery] = useState("");
  const [health, setHealth] = useState(false);
  const [paused, setPaused] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  const boxRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    const qs = new URLSearchParams({ service, limit: "200" });
    if (level) qs.set("level", level);
    if (jobId.trim()) qs.set("job_id", jobId.trim());
    if (query.trim()) qs.set("q", query.trim());
    if (health) qs.set("health", "true");
    try {
      const r = await fetch(`/api/logs?${qs.toString()}`, { cache: "no-store" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        setError(d?.detail?.message ?? `Could not load logs (HTTP ${r.status}).`);
        return;
      }
      setError("");
      setLines((d.lines ?? []) as Line[]);
      setInfo(d.available ? `${(d.files ?? []).length} day file(s) · last 7 days` : "No log folder for this service on the server.");
    } catch {
      setError("Could not reach the server.");
    }
  }, [service, level, jobId, query, health]);

  useEffect(() => {
    void load();
    if (paused) return;
    const id = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(id);
  }, [load, paused]);

  useEffect(() => {
    if (!paused && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
  }, [lines, paused]);

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
      <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Logs</h1>
      <p className="mt-1 text-sm text-zinc-600">
        What the servers did, newest at the bottom. Each generation has a job id (shown on the
        Generate page); type it below to see only that job. Texts, audio, passwords and keys are
        never logged.
      </p>

      <div className="mt-5 flex flex-wrap gap-2" role="tablist">
        {SERVICES.map((s) => (
          <button
            key={s.id}
            role="tab"
            aria-selected={service === s.id}
            type="button"
            onClick={() => setService(s.id)}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium ${service === s.id ? "bg-zinc-900 text-white" : "border border-zinc-300 bg-white text-zinc-700"}`}
          >
            {s.label}
          </button>
        ))}
      </div>

      <div className="mt-4 flex flex-wrap items-end gap-3 text-sm">
        <label>
          <span className="mb-1 block text-xs font-medium text-zinc-600">Level</span>
          <select value={level} onChange={(e) => setLevel(e.target.value)} className="rounded-lg border border-zinc-300 bg-white p-2">
            <option value="">All</option>
            <option value="INFO">INFO and above</option>
            <option value="WARNING">WARNING and above</option>
            <option value="ERROR">ERROR</option>
          </select>
        </label>
        <label>
          <span className="mb-1 block text-xs font-medium text-zinc-600">Job id</span>
          <input value={jobId} onChange={(e) => setJobId(e.target.value.slice(0, 64))} placeholder="e.g. 3f2a…" className="w-64 rounded-lg border border-zinc-300 p-2 font-mono" />
        </label>
        <label>
          <span className="mb-1 block text-xs font-medium text-zinc-600">Search</span>
          <input value={query} onChange={(e) => setQuery(e.target.value.slice(0, 200))} placeholder="text in the line" className="w-48 rounded-lg border border-zinc-300 p-2" />
        </label>
        <label className="flex items-center gap-2 pb-2">
          <input type="checkbox" checked={health} onChange={(e) => setHealth(e.target.checked)} />
          Show health pings
        </label>
        <button type="button" onClick={() => setPaused((p) => !p)} className="rounded-lg border border-zinc-300 bg-white px-3 py-2 font-medium">
          {paused ? "▶ Resume live" : "❚❚ Pause"}
        </button>
        <a href={`/api/logs/download?service=${service}`} className="rounded-lg border border-zinc-300 bg-white px-3 py-2 font-medium text-zinc-700">
          Download today&apos;s log
        </a>
      </div>

      {error && (
        <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}
      <p className="mt-3 text-xs text-zinc-500">
        {info} {paused ? "· paused" : "· live (every 3 s)"} · {lines.length} line(s)
      </p>
      <div ref={boxRef} className="mt-2 h-[60vh] overflow-auto rounded-xl border border-zinc-200 bg-zinc-950 p-3 font-mono text-xs leading-relaxed">
        {lines.length === 0 ? (
          <p className="text-zinc-400">No lines match.</p>
        ) : (
          lines.map((l, i) => {
            const extra = Object.entries(l)
              .filter(([k]) => !HIDE.has(k))
              .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
              .join(" ");
            return (
              <div key={i} className="whitespace-pre-wrap break-all">
                <span className="text-zinc-500">{(l.ts ?? "").replace("T", " ").slice(0, 19)}</span>{" "}
                <span className={`font-semibold ${levelTone(l.level).replace("text-zinc-800", "text-zinc-300")}`}>{l.level ?? ""}</span>{" "}
                <span className="text-zinc-100">{l.msg ?? ""}</span>{" "}
                {l.job_id && (
                  <button type="button" onClick={() => setJobId(String(l.job_id))} className="text-sky-400 underline">
                    {String(l.job_id).slice(0, 8)}
                  </button>
                )}{" "}
                <span className="text-zinc-400">{extra}</span>
              </div>
            );
          })
        )}
      </div>
    </main>
  );
}
