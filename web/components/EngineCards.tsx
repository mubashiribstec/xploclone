"use client";

// Health page: one card per engine (2026-12-07) — installed or not, state,
// licence, watermark, and what it MEASURED on a named host (cost card).
// Admin: free the Qwen memory now.

import { useCallback, useEffect, useState } from "react";
import { Badge, Button } from "@/components/ui";
import { type EngineInfo, engineName, stateText } from "@/components/engines";
import { WATERMARK } from "@/components/generate/ResultCard";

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
  const facts = (e: EngineInfo): [string, string][] => [
    ["Licence", `${e.weights_license}${e.commercial_use ? "" : ", private use only"}`],
    ["Watermark", WATERMARK[e.watermark] ?? e.watermark],
    ...(e.measured?.rtf !== undefined ? ([["Speed", `${e.measured.rtf}× slower than speech`]] as [string, string][]) : []),
    ...(e.measured?.ram_gb !== undefined ? ([["Memory", `about ${e.measured.ram_gb} GB at work`]] as [string, string][]) : []),
    ...(e.measured?.load_s !== undefined ? ([["Loads in", `${e.measured.load_s} s`]] as [string, string][]) : []),
  ];
  const on = engines.filter((e) => e.installed);
  const off = engines.filter((e) => !e.installed);
  return (
    <section aria-labelledby="engines-heading">
      <h2 id="engines-heading" className="text-base font-semibold text-zinc-900">Engines</h2>
      <p className="mb-3 mt-0.5 text-sm text-zinc-600">You choose one per generation. The figures come from our test machine; yours may differ.</p>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {on.map((e) => (
          <article key={e.engine_id} className="card p-4 sm:p-5">
            <div className="flex items-start justify-between gap-2">
              <h3 className="font-semibold text-zinc-900">{engineName(e.engine_id)}</h3>
              <Badge tone={e.state === "loaded" ? "green" : e.state === "not_loaded" ? "grey" : "amber"}>{e.state === "not_loaded" ? "asleep" : stateText(e)}</Badge>
            </div>
            <p className="text-xs text-zinc-500">
              {e.languages.map((l) => (l === "ur" ? "Urdu" : "English")).join(", ")}
              {e.default_for.length ? ", default" : ""}
              {e.state === "not_loaded" ? ". Wakes up when you use it." : ""}
            </p>
            <dl className="mt-3 space-y-1.5 text-sm">
              {facts(e).map(([k, v]) => <div key={k} className="flex justify-between gap-4"><dt className="text-zinc-500">{k}</dt><dd className="text-right text-zinc-800">{v}</dd></div>)}
            </dl>
            {e.measured?.host && <p className="mt-3 text-xs text-zinc-500">Measured on {e.measured.host}</p>}
            {admin && e.engine_id === "qwen3-tts-1.7b" && e.state === "loaded" && <Button size="sm" className="mt-3" onClick={() => void unloadQwen()}>Free its memory now</Button>}
          </article>
        ))}
      </div>
      {off.length > 0 && (
        <p className="mt-3 text-xs leading-relaxed text-zinc-500">Not on this server: {off.map((e) => `${engineName(e.engine_id)} (${e.installed_detail})`).join("; ")}.</p>
      )}
      {msg && <p role="status" className="mt-2 text-sm text-zinc-700">{msg}</p>}
    </section>
  );
}
