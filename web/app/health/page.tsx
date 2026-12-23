"use client";

// Status: can each language speak right now, and if not, why. Test buttons,
// engines with their measured cost, and (owner) safe restart.

import { useCallback, useEffect, useState } from "react";
import EngineCards from "@/components/EngineCards";
import Player from "@/components/Player";
import { Alert, Badge, Button, Card, Disclosure, Page, Skeleton, useConfirm } from "@/components/ui";
import { duration, readError, voiceState } from "@/lib/client";
import { useGeneration } from "@/lib/use-generation";
import { useVoices } from "@/lib/use-voices";

type Slot = { busy: boolean; running: string | null; running_s: number; waiting: number };
type Ready = { ready: boolean; reason: string };
type Health = {
  version?: string;
  device?: string;
  engine?: string;
  chatterbox_revision?: string;
  synthesis?: Record<"english" | "urdu", Slot>;
  readiness?: Record<"en" | "ur", Ready>;
  engine_details?: { ur?: { workers?: number; started_at?: string; loaded_in_s?: number | null; num_step?: number; revision_loaded?: string | null; rss_gb?: number | null } | null };
  speed_s_per_char?: Record<string, number>;
};
const TEST = { en: "Hello, thank you for speaking with me today.", ur: "السلام علیکم۔" };

function Language({ lang, ready, slot }: { lang: "en" | "ur"; ready: Ready; slot?: Slot }) {
  const { voices } = useVoices();
  const gen = useGeneration();
  const [out, setOut] = useState<{ url?: string; error?: string; took?: number } | null>(null);
  const off = ready.reason.includes("not installed");
  const voice = voices.find((v) => voiceState(v).ready && (v.variant === "ur") === (lang === "ur"));
  async function test() {
    setOut(null);
    const started = Date.now();
    // A new take each time: a cached answer would test nothing.
    const o = await gen.run({ text: TEST[lang], voiceId: voice!.voice_id, take: 2 + Math.floor(Math.random() * 9) });
    if (o.ok) setOut({ url: URL.createObjectURL(o.result.blob), took: (Date.now() - started) / 1000 });
    else if (!o.cancelled) setOut({ error: o.message });
  }
  return (
    <Card title={lang === "en" ? "English" : "Urdu"} aside={<Badge tone={ready.ready ? "green" : off ? "grey" : "amber"}>{ready.ready ? "Ready" : off ? "Off" : "Not ready"}</Badge>}>
      <p className="text-sm text-zinc-600">
        {slot?.busy ? `Working on ${slot.running}, ${duration(slot.running_s)} so far${slot.waiting ? `, ${slot.waiting} waiting` : ""}.` : ready.ready ? "Idle, ready for work." : `${ready.reason[0].toUpperCase()}${ready.reason.slice(1)}.`}
      </p>
      {voice && !off && (
        <div className="mt-4 space-y-3">
          {gen.busy ? (
            <div className="flex items-center gap-3 text-sm text-zinc-600">
              <span className="tabular-nums">Testing, {Math.round(gen.job?.percent ?? 0)}%</span>
              <Button size="sm" busy={gen.cancelling} onClick={() => void gen.cancel()}>Cancel</Button>
            </div>
          ) : (
            <Button size="sm" icon="generate" onClick={() => void test()}>Say a test {lang === "en" ? "sentence" : "greeting"}</Button>
          )}
          {out?.url && <><Player src={out.url} label="the test" autoLoad /><p className="text-xs text-zinc-500">Works. Took {duration(out.took)}.</p></>}
          {out?.error && <Alert>{out.error}</Alert>}
        </div>
      )}
    </Card>
  );
}

export default function StatusPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState("");
  const [admin, setAdmin] = useState(false);
  const [note, setNote] = useState("");
  const [tick, setTick] = useState(0);
  const [confirm, ask] = useConfirm();

  const load = useCallback(async () => {
    if (document.hidden) return;
    const r = await fetch("/api/health", { cache: "no-store" }).catch(() => null);
    if (!r?.ok) return setError("The voice server is not answering. If you just updated or restarted it, give it a minute.");
    setError("");
    setHealth(await r.json());
    setTick((t) => t + 1);
  }, []);
  useEffect(() => {
    void load();
    fetch("/api/me").then((r) => (r.ok ? r.json() : {})).then((d: { role?: string }) => setAdmin(d.role === "admin")).catch(() => {});
    const id = window.setInterval(() => void load(), 10_000);
    return () => window.clearInterval(id);
  }, [load]);

  const ur = health?.engine_details?.ur;
  const facts: [string, string][] = health
    ? [
        ["Version", health.version ?? "—"],
        ["Runs on", health.device === "cpu" ? "Processor (CPU)" : (health.device ?? "—")],
        ["English engine", `Chatterbox ${health.engine ?? ""}`],
        ["English weights", (health.chatterbox_revision ?? "—").slice(0, 10)],
        ...(ur
          ? ([
              ["Urdu engine started", ur.started_at ? new Date(ur.started_at).toLocaleString() : "—"],
              ["Urdu loaded in", ur.loaded_in_s ? duration(ur.loaded_in_s) : "still loading"],
              ["Urdu workers", String(ur.workers ?? "?")],
              ["Urdu quality steps", String(ur.num_step ?? "?")],
              ["Urdu memory", `${ur.rss_gb ?? "?"} GB`],
              ["Urdu weights", (ur.revision_loaded ?? "—").slice(0, 10)],
            ] as [string, string][])
          : []),
        ...Object.entries(health.speed_s_per_char ?? {}).map(([k, v]): [string, string] => [`Speed, ${k}`, `${v.toFixed(2)} s per letter`]),
      ]
    : [];

  return (
    <Page title="Status" intro="Updates by itself every 10 seconds.">
      {error && <Alert>{error}</Alert>}
      {!health && !error && <Skeleton rows={2} />}
      {health?.readiness && (
        <div className="grid gap-5 md:grid-cols-2">
          <Language lang="en" ready={health.readiness.en} slot={health.synthesis?.english} />
          <Language lang="ur" ready={health.readiness.ur} slot={health.synthesis?.urdu} />
        </div>
      )}
      {health && <div className="mt-9"><EngineCards admin={admin} tick={tick} /></div>}
      {health && (
        <Card className="mt-5" label="Details">
          <Disclosure title="Technical details">
            <dl className="grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2">
              {facts.map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3 border-b border-zinc-200 py-1.5"><dt className="text-zinc-500">{k}</dt><dd className="truncate text-right tabular-nums text-zinc-800">{v}</dd></div>
              ))}
            </dl>
            {admin && ur && (
              <div className="mt-5 flex flex-wrap items-center gap-3">
                <Button
                  size="sm"
                  icon="refresh"
                  onClick={() => ask({
                    title: "Restart the Urdu engine?",
                    body: "A running Urdu generation is stopped. Loading takes about a minute. English is not affected.",
                    action: "Restart",
                    run: async () => {
                      const r = await fetch("/api/engines/urdu/restart", { method: "POST" });
                      if (!r.ok) return readError(r);
                      setNote("Restarting. This page shows when Urdu is ready again.");
                    },
                  })}
                >
                  Restart the Urdu engine
                </Button>
                <span className="text-xs text-zinc-500">Do this instead of stopping processes on the server.</span>
              </div>
            )}
            {note && <p role="status" className="mt-3 text-sm text-zinc-700">{note}</p>}
          </Disclosure>
        </Card>
      )}
      {confirm}
    </Page>
  );
}
