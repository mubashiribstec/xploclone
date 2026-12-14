"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui";
import EngineCards from "@/components/EngineCards";

type Health = {
  status?: string;
  ready?: boolean;
  version?: string;
  device?: string;
  engine?: string;
  chatterbox_revision?: string;
  chatterbox_revision_resolved?: string | null;
  engines?: Record<string, string>;
  voices?: Record<string, string>;
  // One synthesis slot per engine (audit P1-7): Urdu no longer blocks English.
  synthesis?: Record<"english" | "urdu", { busy: boolean; running: string | null; running_s: number; waiting: number }>;
  // Per-language readiness with a reason (2026-12-07): "ready" alone said
  // yes while the Urdu engine was unreachable.
  readiness?: Record<"en" | "ur", { ready: boolean; reason: string }>;
  engine_details?: {
    en?: { engine?: string; revision?: string; loaded_in_s?: number | null };
    ur?: {
      workers?: number;
      started_at?: string;
      loaded_in_s?: number | null;
      num_step?: number;
      revision_loaded?: string | null;
      current_job?: string | null;
      rss_gb?: number | null;
    } | null;
  };
  speed_s_per_char?: Record<string, number>;
};

function timeOf(iso?: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

// Health page: live API /health via the /api/health proxy, with a
// working Refresh button and a last-checked timestamp.
export default function HealthPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [error, setError] = useState("");
  const [checkedAt, setCheckedAt] = useState("");
  const [role, setRole] = useState<"admin" | "member" | "">("");
  const [auto, setAuto] = useState(true);
  const [restartMsg, setRestartMsg] = useState("");
  const [restarting, setRestarting] = useState(false);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    setState("loading");
    setError("");
    try {
      const res = await fetch("/api/health");
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(typeof body?.detail === "string" ? body.detail : `API returned ${res.status}`);
      }
      setHealth((await res.json()) as Health);
      setTick((t) => t + 1);
      setState("ok");
      setCheckedAt(new Date().toLocaleString());
    } catch (e) {
      setHealth(null);
      setState("error");
      setError(e instanceof Error ? e.message : "Could not reach the API. Is the API server running?");
    }
  }, []);

  useEffect(() => {
    void load();
    fetch("/api/me")
      .then((r) => (r.ok ? r.json() : {}))
      .then((d: { role?: "admin" | "member" }) => setRole(d.role ?? ""))
      .catch(() => {});
  }, [load]);

  useEffect(() => {
    if (!auto) return;
    const id = window.setInterval(() => void load(), 10_000);
    return () => window.clearInterval(id);
  }, [auto, load]);

  async function restartUrdu() {
    if (!window.confirm("Restart the Urdu engine? A running Urdu job is cancelled; loading takes about half a minute.")) return;
    setRestarting(true);
    setRestartMsg("");
    try {
      const r = await fetch("/api/engines/urdu/restart", { method: "POST" });
      const d = await r.json().catch(() => ({}));
      setRestartMsg(r.ok ? "Restarting… this page shows when it is ready again." : d?.detail?.message ?? `Failed (HTTP ${r.status}).`);
    } catch {
      setRestartMsg("Could not reach the server.");
    } finally {
      setRestarting(false);
    }
  }

  const ur = health?.engine_details?.ur ?? null;
  const urReady = health?.readiness?.ur;

  const rows: { label: string; value: string; tone?: "green" | "amber" | "grey" }[] = health
    ? [
        { label: "Liveness", value: health.status ?? "unknown", tone: health.status === "ok" ? "green" : "amber" },
        { label: "Version", value: health.version ?? "—" },
        { label: "Device", value: health.device ?? "—" },
        { label: "Engine", value: health.engine ?? "—" },
        ...(["english", "urdu"] as const).map((k) => {
          const slot = health.synthesis?.[k];
          return {
            label: `Synthesis ${k}`,
            value: slot?.busy
              ? `${slot.running} · ${Math.round(slot.running_s)} s` +
                (slot.waiting ? ` · ${slot.waiting} waiting` : "")
              : "idle",
            tone: (slot?.busy ? "amber" : "green") as "amber" | "green",
          };
        }),
        { label: "Chatterbox revision (pinned)", value: health.chatterbox_revision ?? "—" },
        { label: "Chatterbox revision (loaded)", value: health.chatterbox_revision_resolved ?? "not loaded" },
        ...Object.entries(health.engines ?? {}).map(([k, v]) => ({ label: `Engine ${k}`, value: v })),
        ...Object.entries(health.voices ?? {}).map(([k, v]) => ({
          label: `Voice ${k}`,
          value: v,
          tone: (v === "loaded" ? "green" : "amber") as "green" | "amber",
        })),
      ]
    : [];

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Health</h1>
          <p className="mt-1 text-sm text-zinc-600">
            Live status from the API&apos;s <code className="rounded bg-zinc-100 px-1">GET /health</code>.
            Liveness = the API process answers. Readiness is per language: that engine is loaded,
            reachable, and its last generation did not fail.
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm text-zinc-600">
          <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
          Refresh every 10 s
        </label>
        <button
          type="button"
          onClick={() => void load()}
          disabled={state === "loading"}
          className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-50"
        >
          {state === "loading" ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      {checkedAt && state === "ok" && (
        <p className="mt-2 text-xs text-zinc-500">Last checked: {checkedAt}</p>
      )}
      {error && (
        <div role="alert" className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-800"
          >
            Retry
          </button>
        </div>
      )}
      {health?.readiness && (
        <div className="mt-6 grid gap-4 sm:grid-cols-2">
          {(["en", "ur"] as const).map((lang) => {
            const r = health.readiness![lang];
            return (
              <div key={lang} className={`rounded-2xl border p-4 shadow-sm ${r.ready ? "border-emerald-200 bg-emerald-50" : "border-amber-200 bg-amber-50"}`}>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold">{lang === "en" ? "English" : "Urdu"} — ready?</span>
                  <Badge tone={r.ready ? "green" : "amber"}>{r.ready ? "yes" : "no"}</Badge>
                </div>
                <p className="mt-1 text-sm text-zinc-700">{r.reason}</p>
              </div>
            );
          })}
        </div>
      )}

      {ur && (
        <section className="mt-4 rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm">
          <p className="text-sm">
            <strong>Urdu engine</strong> started at {timeOf(ur.started_at)}
            {ur.loaded_in_s ? ` — model loaded in ${ur.loaded_in_s} s` : " — model loading…"}
            {urReady ? ` — ${urReady.ready ? "ready" : urReady.reason}` : ""}
          </p>
          <p className="mt-1 font-mono text-xs text-zinc-500">
            workers: {ur.workers ?? "?"} · decoding steps: {ur.num_step ?? "?"} · RAM: {ur.rss_gb ?? "?"} GB ·
            {" "}running job: {ur.current_job ?? "none"} · revision {ur.revision_loaded?.slice(0, 7) ?? "—"}
          </p>
          {role === "admin" && (
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => void restartUrdu()}
                disabled={restarting}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-800 hover:bg-zinc-50 disabled:opacity-50"
              >
                {restarting ? "Restarting…" : "Restart Urdu engine"}
              </button>
              <span className="text-xs text-zinc-500">
                Cancels a running Urdu job; the engine reloads (about half a minute). Use this instead of
                killing processes on the server.
              </span>
            </div>
          )}
          {restartMsg && <p className="mt-2 text-sm text-zinc-700">{restartMsg}</p>}
        </section>
      )}

      <EngineCards admin={role === "admin"} tick={tick} />

      {state === "loading" && !health ? (
        <p className="mt-6 text-sm text-zinc-500">Checking API health…</p>
      ) : (
        health && (
          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {rows.map((r) => (
              <div key={r.label} className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm">
                <div className="text-xs font-medium uppercase tracking-wide text-zinc-500">{r.label}</div>
                <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
                  <span className="break-all font-mono text-sm">{r.value}</span>
                  {r.tone && <Badge tone={r.tone}>{r.value}</Badge>}
                </div>
              </div>
            ))}
          </div>
        )
      )}
      <p className="mt-6 text-sm text-zinc-600">
        Docker / GPU status is not shown here — GPU inference is still unverified (see
        docs/BUILD-LOG.md). The Urdu and Qwen engines listen only inside Docker (ports 8001 and
        8002 are not published), so <code className="rounded bg-zinc-100 px-1">curl 127.0.0.1:8001</code> on the
        server is expected to fail; this page asks it through the API.
      </p>
    </main>
  );
}
