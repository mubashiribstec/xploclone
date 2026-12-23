"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "@/components/Icon";
import { Alert, Button, Page, buttonClass } from "@/components/ui";
import { readError } from "@/lib/client";

// Logs page (owner only, 2026-12-07): the API, Urdu engine and web logs,
// read through the API from per-service log volumes (no Docker socket).
// Per-job lines carry the job_id shown on the Generate page.

type Line = { ts?: string; level?: string; msg?: string; job_id?: string; [k: string]: unknown };
const SERVICES = [
  { id: "api", label: "API" },
  { id: "urdu", label: "Urdu" },
  { id: "qwen", label: "Qwen" },
  { id: "web", label: "Website" },
] as const;
const HIDE = new Set(["ts", "level", "msg", "logger", "service"]);

const LEVEL: Record<string, string> = { ERROR: "text-red-400", CRITICAL: "text-red-400", WARNING: "text-amber-300" };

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
  const latest = useRef(0);

  const load = useCallback(async () => {
    const qs = new URLSearchParams({ service, limit: "200" });
    if (level) qs.set("level", level);
    if (jobId.trim()) qs.set("job_id", jobId.trim());
    if (query.trim()) qs.set("q", query.trim());
    if (health) qs.set("health", "true");
    const mine = ++latest.current; // a slow answer for the previous tab is dropped
    const r = await fetch(`/api/logs?${qs}`, { cache: "no-store" }).catch(() => null);
    if (mine !== latest.current) return;
    if (!r?.ok) return setError(r ? await readError(r) : "Could not reach the server.");
    const d = await r.json();
    setError("");
    setLines((d.lines ?? []) as Line[]);
    setInfo(d.available ? "The last 7 days are kept." : "This service keeps no logs on this server.");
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
    <Page
      title="Logs"
      intro="What each part of the server did, newest at the bottom. Texts, audio and passwords are never written here."
      actions={
        <>
          <Button icon={paused ? "play" : "pause"} onClick={() => setPaused((p) => !p)}>{paused ? "Resume" : "Pause"}</Button>
          <a href={`/api/logs/download?service=${service}`} className={buttonClass("secondary")}><Icon name="download" size={16} />Today</a>
        </>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-[10px] bg-zinc-200 p-1" role="group" aria-label="Service">
          {SERVICES.map((s) => (
            <button key={s.id} type="button" aria-pressed={service === s.id} onClick={() => setService(s.id)} className={`min-h-8 rounded-lg px-3 text-sm font-medium ${service === s.id ? "bg-white text-zinc-900 shadow-sm" : "text-zinc-600"}`}>
              {s.label}
            </button>
          ))}
        </div>
        <select aria-label="Level" value={level} onChange={(e) => setLevel(e.target.value)} className="input !w-auto">
          <option value="">Everything</option>
          <option value="WARNING">Warnings and errors</option>
          <option value="ERROR">Errors only</option>
        </select>
        <input type="search" aria-label="Search" placeholder="Search" value={query} maxLength={200} onChange={(e) => setQuery(e.target.value)} className="input !w-44" />
        <input type="search" aria-label="Job id" placeholder="Job id" value={jobId} maxLength={64} onChange={(e) => setJobId(e.target.value)} className="input !w-44 font-mono" />
        <label className="flex items-center gap-2 text-sm text-zinc-600"><input type="checkbox" checked={health} onChange={(e) => setHealth(e.target.checked)} />Health checks</label>
      </div>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <div ref={boxRef} tabIndex={0} role="region" aria-label="Log lines" className="console h-[65vh] overflow-auto rounded-xl p-4 font-mono text-xs leading-relaxed">
        {lines.length === 0 ? (
          <p className="opacity-60">Nothing matches.</p>
        ) : (
          lines.map((l, i) => (
            <div key={i} className="whitespace-pre-wrap break-words">
              <span className="opacity-50">{(l.ts ?? "").replace("T", " ").slice(0, 19)}</span>{" "}
              {l.level && l.level !== "INFO" && <span className={`font-semibold ${LEVEL[l.level] ?? ""}`}>{l.level} </span>}
              <span>{l.msg ?? ""}</span>{" "}
              {l.job_id && <button type="button" title="Show only this job" onClick={() => setJobId(String(l.job_id))} className="text-sky-300 underline">{String(l.job_id).slice(0, 8)}</button>}{" "}
              <span className="opacity-60">
                {Object.entries(l).filter(([k]) => !HIDE.has(k) && k !== "job_id").map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" ")}
              </span>
            </div>
          ))
        )}
      </div>
      <p className="mt-2 text-xs text-zinc-500">{paused ? "Paused." : "Updates every 3 seconds."} {info}</p>
    </Page>
  );
}
