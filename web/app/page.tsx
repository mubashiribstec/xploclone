"use client";

// Generate: a voice, a text, one button. The job logic is in
// lib/use-generation.ts, the pieces of the page in components/generate/.

import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import JobProgress from "@/components/JobProgress";
import { engineName, enginesFor, takesPresets } from "@/components/engines";
import ResultCard from "@/components/generate/ResultCard";
import ScriptEditor, { MAX_CHARS } from "@/components/generate/ScriptEditor";
import { EngineSettings, type SettingsValue, StyleSettings } from "@/components/generate/Settings";
import VoiceSelect from "@/components/generate/VoiceSelect";
import { Alert, Button, Card, LinkButton, Page, useToast } from "@/components/ui";
import { isUrdu, store, voiceSoon, voiceState, voiceTitle, when } from "@/lib/client";
import { DEFAULTS, isPreset, styleFor } from "@/lib/style";
import { type GenResult, type Outcome, useGeneration } from "@/lib/use-generation";
import { useEngines, useVoices } from "@/lib/use-voices";

type HistoryEntry = { text: string; voice_id: string; preset: string; at: string; status?: "done" | "cancelled" | "error"; engine?: string; speed?: number };
const HISTORY_KEY = "xploclone-history-v1";
const SETTINGS_KEY = "xploclone-settings-v2";
const DRAFT_KEY = "xploclone-draft-v1";
const STREAM_KEY = "xploclone-play-while-generating-v1";

function Generate() {
  const params = useSearchParams();
  const { voices, state: voicesState, reload } = useVoices();
  const { engines, failed: enginesFailed } = useEngines();
  const [voiceId, setVoiceId] = useState("");
  const [text, setText] = useState("");
  const [settings, setSettings] = useState<SettingsValue>({ preset: "natural", tuning: DEFAULTS.natural, speed: 1, engine: "" });
  const [playLive, setPlayLive] = useState(true);
  const [result, setResult] = useState<GenResult | null>(null);
  const [compare, setCompare] = useState<GenResult[]>([]);
  const [compareWith, setCompareWith] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [allHistory, setAllHistory] = useState(false);
  const [toast, showToast] = useToast();
  const loaded = useRef(false);

  const gen = useGeneration((o, saved) => {
    if (saved.text) setText(saved.text);
    settle(o, saved.voiceId, saved.text);
  });

  // What was here last time: draft, settings, history.
  useEffect(() => {
    setText(store.get(DRAFT_KEY, ""));
    const s = store.get<Partial<SettingsValue & { voiceId: string }>>(SETTINGS_KEY, {});
    setSettings((cur) => ({
      ...cur,
      ...(s.preset && isPreset(s.preset) ? { preset: s.preset, tuning: { ...DEFAULTS[s.preset], ...s.tuning } } : {}),
      speed: s.speed ?? 1,
    }));
    setPlayLive(store.get<number>(STREAM_KEY, 1) !== 0);
    setHistory(store.get<HistoryEntry[]>(HISTORY_KEY, []).slice(0, 50));
    loaded.current = true;
  }, []);
  useEffect(() => {
    if (!loaded.current) return;
    const id = window.setTimeout(() => store.set(DRAFT_KEY, text.slice(0, 20_000)), 400);
    return () => window.clearTimeout(id);
  }, [text]);
  useEffect(() => {
    if (loaded.current && voiceId) store.set(SETTINGS_KEY, { ...settings, voiceId });
  }, [settings, voiceId]);

  // The voice asked for (?voice=), else last time's, else the first ready one.
  const wanted = params.get("voice");
  useEffect(() => {
    if (!voices.length || voices.some((v) => v.voice_id === voiceId)) return;
    const last = store.get<{ voiceId?: string }>(SETTINGS_KEY, {}).voiceId;
    const pick =
      voices.find((v) => v.voice_id === wanted) ??
      voices.find((v) => v.voice_id === last && voiceSoon(v)) ??
      voices.find(voiceSoon) ??
      voices[0];
    setVoiceId(pick.voice_id);
  }, [voices, voiceId, wanted]);

  const voice = voices.find((v) => v.voice_id === voiceId);
  const urdu = isUrdu(voice);
  const lang = urdu ? "ur" : "en";
  const langEngines = useMemo(() => enginesFor(engines, lang), [engines, lang]);
  const defaultId = langEngines.find((e) => e.default_for.includes(lang))?.engine_id ?? "";
  const engineId = settings.engine || defaultId;
  const others = langEngines.filter((e) => e.installed && e.engine_id !== engineId);
  // Another language: the chosen engine may not speak it — back to its default.
  useEffect(() => {
    setCompareWith("");
    setSettings((s) => (s.engine && langEngines.length && !langEngines.some((e) => e.engine_id === s.engine) ? { ...s, engine: "" } : s));
  }, [langEngines]);

  const ready = voice !== undefined && voiceState(voice).ready;
  // Wait for the engine list: it decides whether a style can be sent.
  const canGo = (engines.length > 0 || enginesFailed) && ready && !gen.busy && text.trim().length > 0 && text.length <= MAX_CHARS;

  function remember(e: HistoryEntry) {
    setHistory((prev) => {
      const next = [e, ...prev].slice(0, 50);
      store.set(HISTORY_KEY, next);
      return next;
    });
  }
  function settle(o: Outcome, forVoice: string, forText: string): GenResult | null {
    const entry = { text: forText, voice_id: forVoice, preset: settings.preset, at: new Date().toISOString(), speed: settings.speed };
    if (o.ok) {
      setResult(o.result);
      remember({ ...entry, preset: o.result.preset, status: "done", engine: o.result.engine });
      return o.result;
    }
    if (o.cancelled) setNote(o.message);
    else setError(o.message);
    if (forText) remember({ ...entry, status: o.cancelled ? "cancelled" : "error" });
    return null;
  }

  async function speak(opts: { take?: number; engine?: string; live?: boolean } = {}): Promise<GenResult | null> {
    const engine = opts.engine ?? settings.engine;
    setError("");
    setNote("");
    // Presets are Chatterbox settings. Decided by the engine that will really
    // run — also when it is the server's DEFAULT (audit 2026-12-23).
    const effective = engine || defaultId;
    const o = await gen.run({
      text,
      voiceId,
      engine,
      speed: settings.speed,
      take: opts.take,
      style: takesPresets(effective) ? styleFor(settings.preset, settings.tuning) : undefined,
      stream: (opts.live ?? playLive) && !urdu,
    });
    return settle(o, voiceId, text);
  }

  async function speakWithBoth() {
    setCompare([]);
    setResult(null);
    for (const id of [engineId, compareWith]) {
      const r = await speak({ engine: id, live: false });
      if (!r) return;
      setCompare((prev) => [...prev, r]);
      setResult(null);
    }
  }

  function reuse(h: HistoryEntry) {
    setText(h.text);
    if (voices.some((v) => v.voice_id === h.voice_id)) setVoiceId(h.voice_id);
    if (isPreset(h.preset)) setSettings((s) => ({ ...s, preset: h.preset as SettingsValue["preset"], tuning: DEFAULTS[h.preset as SettingsValue["preset"]], speed: h.speed ?? 1 }));
    window.scrollTo({ top: 0 });
    showToast("Loaded. Press Generate to say it again.");
  }

  return (
    <Page title="Generate" intro="Type something and hear it in your own voice.">
      {voicesState === "error" && (
        <div className="mb-4">
          <Alert actions={<Button size="sm" onClick={() => void reload()}>Try again</Button>}>The voice server is not answering. See the Status page.</Alert>
        </div>
      )}
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="space-y-5">
          <section aria-label="Text and voice" className="card">
            <div className="border-b border-zinc-200 p-4 sm:px-5">
              <VoiceSelect voices={voices} value={voiceId} loading={voicesState === "loading"} disabled={gen.busy} onChange={setVoiceId} />
            </div>
            <ScriptEditor text={text} onText={setText} urdu={urdu} voiceId={voiceId} disabled={gen.busy} />
            <div className="sticky bottom-0 z-10 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-b-[14px] border-t border-zinc-200 bg-white p-3 sm:px-5">
              <Button variant="primary" size="lg" icon="generate" busy={gen.busy} disabled={!canGo} onClick={() => void speak()} className="w-full sm:w-auto">
                {gen.busy ? "Generating" : "Generate"}
              </Button>
              {urdu ? (
                <span className="text-xs leading-relaxed text-zinc-500">Urdu runs on the processor: a sentence can take minutes. You can leave this page; the result goes to your Library.</span>
              ) : (
                <label className="flex min-h-8 items-center gap-2 text-sm text-zinc-600">
                  <input type="checkbox" checked={playLive} onChange={(e) => { setPlayLive(e.target.checked); store.set(STREAM_KEY, e.target.checked ? 1 : 0); }} />
                  Play while it generates
                </label>
              )}
            </div>
          </section>

          {error && (
            <Alert
              actions={others.map((e) => (
                <Button key={e.engine_id} size="sm" disabled={!canGo} onClick={() => { setSettings((s) => ({ ...s, engine: e.engine_id === defaultId ? "" : e.engine_id })); void speak({ engine: e.engine_id }); }}>
                  Try with {engineName(e.engine_id)}
                </Button>
              ))}
            >
              {error}
            </Alert>
          )}
          {note && <Alert tone="grey">{note} Nothing was saved.</Alert>}
          {gen.busy && <JobProgress job={gen.job} cancelling={gen.cancelling} onCancel={() => void gen.cancel()} />}
          {result && !gen.busy && compare.length === 0 && (
            <ResultCard result={result} busy={gen.busy} onAgain={canGo && result.text === text ? () => void speak({ take: result.take + 1 }) : undefined} />
          )}
          {compare.length > 0 && (
            <div className="grid gap-5 xl:grid-cols-2">
              {compare.map((r) => <ResultCard key={r.engine} result={r} title={engineName(r.engine)} />)}
            </div>
          )}

          {history.length > 0 && (
            <Card title="Recent" aside={<Button size="sm" variant="ghost" onClick={() => { store.remove(HISTORY_KEY); setHistory([]); showToast("Recent list cleared. Your Library is untouched."); }}>Clear</Button>}>
              <ul className="-mx-2">
                {history.slice(0, allHistory ? 50 : 5).map((h, i) => {
                  const v = voices.find((x) => x.voice_id === h.voice_id);
                  return (
                    <li key={`${h.at}-${i}`}>
                      <button type="button" onClick={() => reuse(h)} className="block w-full rounded-lg px-2 py-2 text-left hover:bg-zinc-50" title="Load this text again">
                        <span dir="auto" className="line-clamp-1 text-sm text-zinc-800">{h.text}</span>
                        <span className="text-xs text-zinc-500">
                          {v ? voiceTitle(v) : h.voice_id} · {when(Date.parse(h.at) / 1000)}
                          {h.status === "error" ? " · failed" : h.status === "cancelled" ? " · cancelled" : ""}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              {history.length > 5 && <Button size="sm" variant="ghost" onClick={() => setAllHistory((a) => !a)}>{allHistory ? "Show fewer" : `Show all ${history.length}`}</Button>}
            </Card>
          )}
          {voicesState === "ok" && voices.length > 0 && !voices.some((v) => voiceState(v).ready) && !voices.some((v) => v.reason?.endsWith("loading")) && (
            <Alert tone="indigo" actions={<LinkButton size="sm" href="/record" icon="record">Record my voice</LinkButton>}>
              No voice is ready yet. Read a few sentences aloud and you can start.
            </Alert>
          )}
        </div>
        <div className="space-y-5">
          <StyleSettings value={settings} onChange={setSettings} engineId={engineId} />
          <EngineSettings engines={langEngines} value={settings.engine} defaultId={defaultId} busy={gen.busy} onChange={(engine) => setSettings((s) => ({ ...s, engine }))} compareWith={compareWith} onCompareWith={setCompareWith} onCompare={() => canGo && void speakWithBoth()} />
        </div>
      </div>
      {toast}
    </Page>
  );
}

export default function GeneratePage() {
  return (
    <Suspense fallback={<Page title="Generate">{null}</Page>}>
      <Generate />
    </Suspense>
  );
}
