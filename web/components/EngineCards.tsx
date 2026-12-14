"use client";

// Health page: one card per engine (2026-12-07) — installed or not, state,
// licence, watermark, and what it MEASURED on a named host (cost card).
// Admin: free the Qwen memory now.

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui";
import { type EngineInfo, engineName, stateText } from "@/components/engines";

export default function EngineCards({ admin, tick }: { admin: boolean; tick: number }) {
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [msg, setMsg] = useState("");
  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/engines", { cache: "no-store" });
      if (r.ok) setEngines(((await r.json()).engines ?? []) as EngineInfo[]);
    } catch {}
  }, []);
  useEffect(() => {
    void load();
  }, [load, tick]);

  async function unloadQwen() {
    setMsg("");
    const r = await fetch("/api/engines/qwen/unload", { method: "POST" }).catch(() => null);
    setMsg(r?.ok ? "Qwen3-TTS memory freed. The next Qwen job loads it again (~30 s)." : "Could not unload.");
    void load();
  }

  if (engines.length === 0) return null;
  return (
    <section aria-labelledby="engines-heading" className="mt-6">
      <h2 id="engines-heading" className="text-base font-semibold">Engines</h2>
      <p className="mt-1 text-xs text-zinc-500">
        Installed engines are chosen per generation; one runs at a time. Numbers are what was measured
        on the host named on each card — your server may differ.
      </p>
      <div className="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {engines.map((e) => (
          <div key={e.engine_id} className={`rounded-2xl border p-4 shadow-sm ${e.installed ? "border-zinc-200 bg-white" : "border-zinc-200 bg-zinc-50 text-zinc-500"}`}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold">{engineName(e.engine_id)}</span>
              <Badge tone={!e.installed ? "grey" : e.state === "loaded" || e.state === "not_loaded" ? "green" : "amber"}>
                {stateText(e)}
              </Badge>
            </div>
            <p className="mt-1 text-xs">
              {e.languages.map((l) => (l === "ur" ? "Urdu" : "English")).join(", ")} · {e.device.toUpperCase()}
              {e.default_for.length ? " · default" : ""}
            </p>
            <dl className="mt-2 space-y-0.5 text-xs">
              <div>Weights: {e.weights_license}{e.commercial_use ? "" : " (non-commercial)"}</div>
              <div>Watermark: {e.watermark}</div>
              {e.measured?.rtf !== undefined && <div>Speed: {e.measured.rtf}× slower than real time</div>}
              {e.measured?.ram_gb !== undefined && <div>RAM: ~{e.measured.ram_gb} GB while working</div>}
              {e.measured?.load_s !== undefined && <div>Load: {e.measured.load_s} s</div>}
              {e.measured?.note && <div className="text-zinc-500">{e.measured.note}</div>}
              {e.measured?.host && <div className="text-zinc-400">Measured: {e.measured.host}</div>}
              {!e.installed && <div>{e.installed_detail}</div>}
            </dl>
            {admin && e.engine_id === "qwen3-tts-1.7b" && e.installed && e.state === "loaded" && (
              <button
                type="button"
                onClick={() => void unloadQwen()}
                className="mt-3 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-800 hover:bg-zinc-50"
              >
                Free its memory now
              </button>
            )}
          </div>
        ))}
      </div>
      {msg && <p className="mt-2 text-sm text-zinc-700">{msg}</p>}
    </section>
  );
}
