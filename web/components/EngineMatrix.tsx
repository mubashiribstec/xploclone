"use client";

// Which engine can speak which voice (2026-12-07). Rows: the kinds of voice
// (English US / British, Urdu); columns: every engine this build knows.
// Read from GET /api/engines — installed here or not, never guessed.

import { useEffect, useState } from "react";
import { type EngineInfo, engineName, stateText } from "@/components/engines";

const ROWS: { label: string; lang: "en" | "ur" }[] = [
  { label: "English (US)", lang: "en" },
  { label: "English (British)", lang: "en" },
  { label: "Urdu", lang: "ur" },
];

export default function EngineMatrix() {
  const [engines, setEngines] = useState<EngineInfo[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    void (async () => {
      try {
        const r = await fetch("/api/engines", { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        setEngines(((await r.json()).engines ?? []) as EngineInfo[]);
      } catch {
        setFailed(true);
      }
    })();
  }, []);
  if (failed) return <p className="mt-6 text-sm text-zinc-500">Engine list unavailable (API not answering).</p>;
  if (!engines) return null;
  return (
    <section aria-labelledby="matrix-heading" className="mt-8 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
      <h2 id="matrix-heading" className="text-base font-semibold">Which engine can speak which voice</h2>
      <p className="mt-1 text-xs text-zinc-500">
        Choose the engine per generation on the Generate page. Every engine clones from the same
        recordings; Urdu also needs what you say in the recording.
      </p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[32rem] text-left text-sm">
          <thead>
            <tr className="text-xs text-zinc-500">
              <th className="py-2 pr-3 font-medium">Voice</th>
              {engines.map((e) => (
                <th key={e.engine_id} className="py-2 pr-3 font-medium">
                  {engineName(e.engine_id)}
                  <span className="block font-normal">{stateText(e)}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => (
              <tr key={row.label} className="border-t border-zinc-100">
                <td className="py-2 pr-3 font-medium">{row.label}</td>
                {engines.map((e) => {
                  const speaks = e.languages.includes(row.lang);
                  const isDefault = e.default_for.includes(row.lang);
                  return (
                    <td key={e.engine_id} className="py-2 pr-3">
                      {!speaks ? (
                        <span className="text-zinc-400" title="This engine does not speak this language.">—</span>
                      ) : !e.installed ? (
                        <span className="text-zinc-500" title={e.installed_detail}>not installed</span>
                      ) : (
                        <span className="text-emerald-700">✓{isDefault ? " default" : ""}</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-xs text-zinc-500">
        Licences: {engines.filter((e) => !e.commercial_use).map((e) => engineName(e.engine_id)).join(", ") || "none"}{" "}
        {engines.some((e) => !e.commercial_use) ? "— non-commercial weights (private use only)." : ""}
      </p>
    </section>
  );
}
