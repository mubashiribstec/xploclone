"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Badge } from "@/components/ui";
import { type Level, WavRecorder, micUnavailableReason } from "@/lib/wav-recorder";

// Record page (2026-12-03, owner request: "train the model by talking
// directly, with wording that covers every sound"). The prompts come from
// docs/recording-scripts/ (api/prompts/*.json): consent statement first,
// then sustained vowels, sentences, questions, numbers, accent words,
// natural range, prosody, regional sets and sound-coverage sentences —
// together they contain every English sound / Urdu letter and aspirate.
// Each take is saved on the server at once, with plain-language quality
// warnings. "Use my takes as the voice" turns the cleanest takes into the
// voice's reference; "Download training set" exports them for fine-tuning.

type Voice = { voice_id: string; person: string; label: string; variant: string; status: string; language: string };
type Take = {
  prompt_id: string;
  duration_s: number;
  score: { quality: number; snr_db: number; clipped_pct: number; speech_ratio: number };
  warnings: string[];
  recorded_at: number;
};
type Prompt = {
  id: string;
  section: string;
  kind: "vowel" | "sentence" | "long";
  text: string;
  roman?: string;
  note: string;
  max_seconds: number;
  consent?: boolean;
  take: Take | null;
};
type Summary = {
  prompts_total: number;
  prompts_recorded: number;
  recorded_seconds: number;
  target_seconds: number;
  consent: boolean;
  with_warnings: number;
};

function fmtMin(s: number): string {
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.round(s % 60)).padStart(2, "0")}`;
}

function LevelMeter({ level, recording }: { level: Level | null; recording: boolean }) {
  const db = level ? 20 * Math.log10(Math.max(level.rms, 1e-5)) : -100;
  const pct = Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
  const tone = level?.clipped ? "bg-red-600" : db > -12 ? "bg-amber-500" : db > -40 ? "bg-emerald-500" : "bg-zinc-400";
  return (
    <div aria-label="Microphone level" className="w-full">
      <div className="h-3 w-full overflow-hidden rounded-full bg-zinc-200">
        <div className={`h-3 ${tone} transition-[width] duration-75`} style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        {level === null
          ? "Microphone off"
          : level.clipped
            ? "Too loud — move back a little or lower the mic gain."
            : db < -45
              ? recording
                ? "Very quiet — speak up or move closer."
                : "Listening (silence)"
              : recording
                ? "Recording…"
                : "Listening — this is your level"}
      </p>
    </div>
  );
}

function RecordInner() {
  const params = useSearchParams();
  const [voices, setVoices] = useState<Voice[]>([]);
  const [voiceId, setVoiceId] = useState("");
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [idx, setIdx] = useState(0);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [own, setOwn] = useState(false);
  const [autoNext, setAutoNext] = useState(true);
  const [recording, setRecording] = useState(false);
  const [saving, setSaving] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState<Level | null>(null);
  const [micBlocked, setMicBlocked] = useState<string | null>(null);
  const [showList, setShowList] = useState(false);
  const [building, setBuilding] = useState(false);
  const rec = useRef<WavRecorder | null>(null);
  const startedAt = useRef(0);

  useEffect(() => {
    setMicBlocked(micUnavailableReason());
    fetch("/api/voices")
      .then((r) => (r.ok ? r.json() : { voices: [] }))
      .then((d: { voices?: Voice[] }) => {
        const list = d.voices ?? [];
        setVoices(list);
        const wanted = params.get("voice");
        setVoiceId(list.find((v) => v.voice_id === wanted)?.voice_id ?? list[0]?.voice_id ?? "");
      })
      .catch(() => setErr("Could not load your voices."));
    return () => rec.current?.close();
  }, [params]);

  const load = useCallback(
    async (keepIndex = false) => {
      if (!voiceId) return;
      const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}/prompts`);
      const d = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErr(d?.detail?.message ?? `Could not load the prompts (HTTP ${res.status}).`);
        return;
      }
      setPrompts(d.prompts as Prompt[]);
      setSummary(d.summary as Summary);
      if (!keepIndex) {
        const first = (d.prompts as Prompt[]).findIndex((p) => !p.take);
        setIdx(first >= 0 ? first : 0);
      }
    },
    [voiceId],
  );

  useEffect(() => {
    setErr("");
    setInfo("");
    void load();
  }, [load]);

  // Recording timer + auto-stop at the prompt's limit.
  const prompt = prompts[idx];
  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => {
      const s = (performance.now() - startedAt.current) / 1000;
      setElapsed(s);
      if (prompt && s >= prompt.max_seconds) void stopAndSave();
    }, 100);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recording, prompt]);

  async function openMic() {
    setErr("");
    try {
      if (!rec.current) rec.current = new WavRecorder();
      rec.current.onLevel = (l) => setLevel(l);
      await rec.current.open();
    } catch (e) {
      const name = (e as { name?: string })?.name;
      setErr(
        name === "NotAllowedError"
          ? "The browser blocked the microphone. Allow it for this site (the lock / camera icon in the address bar) and try again."
          : "Could not open the microphone. Is one connected?",
      );
    }
  }

  async function startRec() {
    if (!prompt || !own || saving) return;
    await openMic();
    if (!rec.current?.isOpen) return;
    setInfo("");
    setErr("");
    await rec.current.start();
    startedAt.current = performance.now();
    setElapsed(0);
    setRecording(true);
  }

  async function stopAndSave() {
    if (!rec.current || !recording || !prompt) return;
    setRecording(false);
    const { wav, seconds } = rec.current.stop();
    if (seconds < 0.5) {
      setErr("That was too short — press Record, read the whole prompt, then Stop.");
      return;
    }
    setSaving(true);
    try {
      const res = await fetch(
        `/api/voices/${encodeURIComponent(voiceId)}/takes/${encodeURIComponent(prompt.id)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "audio/wav", "X-Own-Voice-Confirmed": "true" },
          body: wav,
        },
      );
      const d = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErr(d?.detail?.message ?? `Saving failed (HTTP ${res.status}).`);
        return;
      }
      const take = d.take as Take;
      setPrompts((ps) => ps.map((p) => (p.id === prompt.id ? { ...p, take } : p)));
      setSummary(d.summary as Summary);
      if (prompt.consent) setInfo("Consent recorded — this voice can now be used. Carry on with the prompts.");
      if (take.warnings.length === 0 && autoNext) {
        const next = prompts.findIndex((p, i) => i > idx && !p.take);
        if (next >= 0) window.setTimeout(() => setIdx(next), 700);
      }
    } catch {
      setErr("Saving failed — could not reach the server.");
    } finally {
      setSaving(false);
    }
  }

  // Space = record / stop (not while typing in a field).
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      if (e.code !== "Space" || ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(t.tagName)) return;
      e.preventDefault();
      if (recording) void stopAndSave();
      else void startRec();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  async function useAsVoice() {
    setBuilding(true);
    setErr("");
    setInfo("");
    try {
      const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}/takes/use-as-reference`, { method: "POST" });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) setErr(d?.detail?.message ?? `Failed (HTTP ${res.status}).`);
      else
        setInfo(
          `Done: ${d.takes_used.length} takes (${d.seconds} s) joined into one recording and added to this voice. ` +
            (d.status === "loaded" ? "The voice is ready — try it on the Generate page." : "See the Voices page for its status."),
        );
    } catch {
      setErr("Could not reach the server.");
    } finally {
      setBuilding(false);
    }
  }

  const sections = useMemo(() => {
    const out: { name: string; items: { p: Prompt; i: number }[] }[] = [];
    prompts.forEach((p, i) => {
      const last = out[out.length - 1];
      if (last && last.name === p.section) last.items.push({ p, i });
      else out.push({ name: p.section, items: [{ p, i }] });
    });
    return out;
  }, [prompts]);

  const voice = voices.find((v) => v.voice_id === voiceId);
  const urdu = voice?.variant === "ur";
  const consentDone = summary?.consent ?? false;
  const locked = prompt && !prompt.consent && !consentDone;
  const pct = summary ? Math.min(100, (summary.recorded_seconds / summary.target_seconds) * 100) : 0;

  return (
    <main className="mx-auto max-w-5xl px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Record your voice</h1>
          <p className="mt-1 max-w-2xl text-sm text-zinc-600">
            Read each prompt aloud. Together they contain every sound of the language, so the
            recordings teach the system how <em>you</em> say all of them. Each take is saved at once.
          </p>
        </div>
        <label className="text-sm">
          <span className="mb-1 block font-medium">Voice</span>
          <select
            value={voiceId}
            onChange={(e) => setVoiceId(e.target.value)}
            className="rounded-lg border border-zinc-300 bg-white p-2 text-sm"
          >
            {voices.map((v) => (
              <option key={v.voice_id} value={v.voice_id}>
                {v.person} — {v.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {voices.length === 0 && (
        <p className="mt-6 rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600">
          You have no voices yet. Add one on the <a href="/voices" className="underline">Voices page</a> first.
        </p>
      )}

      {micBlocked && (
        <div role="alert" className="mt-6 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <p className="font-semibold">The browser does not allow the microphone on this address.</p>
          <p className="mt-1">
            Browsers only give websites the microphone over a secure (https) connection. Open the
            secure address the installer printed — <code>https://&lt;server-ip&gt;:3443</code> — and
            accept the certificate warning once (the certificate is made by your own server).
            Until then you can record on your phone and upload the file on the Voices page.
          </p>
        </div>
      )}

      {summary && (
        <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <span>
              <strong>{summary.prompts_recorded}</strong> of {summary.prompts_total} prompts ·{" "}
              <strong>{fmtMin(summary.recorded_seconds)}</strong> recorded (full set ≈ 20 min)
              {summary.with_warnings > 0 && (
                <span className="text-amber-700"> · {summary.with_warnings} with warnings</span>
              )}
            </span>
            <span className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void useAsVoice()}
                disabled={building || !consentDone}
                title="Join your cleanest takes (about 15–20 s) into the recording the voice is copied from."
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-40"
              >
                {building ? "Building…" : "Use my takes as the voice"}
              </button>
              <a
                href={`/api/voices/${encodeURIComponent(voiceId)}/takes/export`}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 hover:bg-zinc-50"
              >
                Download training set (.zip)
              </a>
            </span>
          </div>
          <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-zinc-100">
            <div className="h-2 bg-indigo-500" style={{ width: `${pct}%` }} />
          </div>
          <p className="mt-2 text-xs text-zinc-500">
            How the takes are used: the voice engine copies a voice from about 15 seconds of clean
            speech, so a handful of clean takes already change the voice (button above). The full
            set is the training data for fine-tuning the model to your voice later — that step
            needs a GPU and is not run on this server.
          </p>
        </section>
      )}

      {prompt && (
        <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-500">
            <span>{prompt.section}</span>
            <span>
              Prompt {idx + 1} of {prompts.length}
              {prompt.take && (
                <Badge tone={prompt.take.warnings.length ? "amber" : "green"}>
                  {prompt.take.warnings.length ? " Recorded · check" : " Recorded"}
                </Badge>
              )}
            </span>
          </div>
          <p
            dir={urdu ? "rtl" : "ltr"}
            lang={urdu ? "ur" : "en"}
            className={`mt-4 font-medium text-zinc-900 ${urdu ? "text-3xl leading-[2.4]" : "text-2xl leading-relaxed"} ${
              prompt.kind === "long" ? "text-lg leading-relaxed" : ""
            }`}
          >
            {prompt.text}
          </p>
          {prompt.roman && <p className="mt-2 text-sm italic text-zinc-500">{prompt.roman}</p>}
          {prompt.note && (
            <p className="mt-3 rounded-lg bg-zinc-50 p-2 text-sm text-zinc-700">
              <span className="font-medium">How: </span>
              {prompt.note}
            </p>
          )}
          {prompt.consent && (
            <p className="mt-3 rounded-lg bg-indigo-50 p-2 text-sm text-indigo-900">
              This first recording is your consent. The voice cannot be used until it is saved, and
              it is kept as the record that you agreed.
            </p>
          )}

          <div className="mt-6 grid gap-4 sm:grid-cols-[auto_1fr] sm:items-center">
            {recording ? (
              <button
                type="button"
                onClick={() => void stopAndSave()}
                className="rounded-full bg-red-600 px-8 py-4 text-base font-semibold text-white shadow hover:bg-red-700"
              >
                ■ Stop · {elapsed.toFixed(1)} s
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void startRec()}
                disabled={!own || saving || Boolean(micBlocked) || Boolean(locked)}
                className="rounded-full bg-zinc-900 px-8 py-4 text-base font-semibold text-white shadow hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {saving ? "Saving…" : prompt.take ? "● Record again" : "● Record"}
              </button>
            )}
            <LevelMeter level={level} recording={recording} />
          </div>
          {!micBlocked && level === null && (
            <button
              type="button"
              onClick={() => void openMic()}
              className="mt-3 text-sm font-medium text-indigo-700 underline"
            >
              Test the microphone level first
            </button>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} />
              I am {voice?.person ?? "the owner of this voice"}, recording my own voice
            </label>
            <label className="flex items-center gap-2 text-zinc-600">
              <input type="checkbox" checked={autoNext} onChange={(e) => setAutoNext(e.target.checked)} />
              Go to the next prompt after a clean take
            </label>
            <span className="text-xs text-zinc-500">Space = record / stop</span>
          </div>
          {locked && (
            <p className="mt-3 text-sm text-amber-800">Record the consent statement (prompt 1) first.</p>
          )}

          {prompt.take && (
            <div className="mt-5 rounded-lg border border-zinc-200 p-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  Saved take: {prompt.take.duration_s} s · quality {prompt.take.score.quality}/100 · noise gap{" "}
                  {prompt.take.score.snr_db} dB
                </span>
                <audio
                  controls
                  preload="none"
                  src={`/api/voices/${encodeURIComponent(voiceId)}/takes/${encodeURIComponent(prompt.id)}/audio?t=${prompt.take.recorded_at}`}
                  className="h-8"
                />
              </div>
              {prompt.take.warnings.length > 0 && (
                <ul className="mt-2 list-disc pl-5 text-amber-800">
                  {prompt.take.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="mt-5 flex justify-between">
            <button
              type="button"
              onClick={() => setIdx((i) => Math.max(0, i - 1))}
              disabled={idx === 0 || recording}
              className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium hover:bg-zinc-50 disabled:opacity-40"
            >
              ← Previous
            </button>
            <button
              type="button"
              onClick={() => setShowList((v) => !v)}
              className="text-sm font-medium text-zinc-600 underline"
            >
              {showList ? "Hide all prompts" : "Show all prompts"}
            </button>
            <button
              type="button"
              onClick={() => setIdx((i) => Math.min(prompts.length - 1, i + 1))}
              disabled={idx >= prompts.length - 1 || recording}
              className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium hover:bg-zinc-50 disabled:opacity-40"
            >
              Next →
            </button>
          </div>
        </section>
      )}

      {err && (
        <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {err}
        </p>
      )}
      {info && (
        <p role="status" className="mt-4 rounded-lg bg-emerald-50 p-3 text-sm text-emerald-800">
          {info}
        </p>
      )}

      {showList && (
        <section className="mt-6 space-y-4">
          {sections.map((s) => (
            <div key={s.name} className="rounded-2xl border border-zinc-200 bg-white p-4">
              <h2 className="text-sm font-semibold">{s.name}</h2>
              <ol className="mt-2 space-y-1">
                {s.items.map(({ p, i }) => (
                  <li key={p.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setIdx(i);
                        window.scrollTo({ top: 0, behavior: "smooth" });
                      }}
                      className={`flex w-full items-start gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-zinc-50 ${
                        i === idx ? "bg-indigo-50" : ""
                      }`}
                    >
                      <span
                        aria-label={p.take ? (p.take.warnings.length ? "recorded, check" : "recorded") : "not recorded"}
                        className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${
                          p.take ? (p.take.warnings.length ? "bg-amber-500" : "bg-emerald-500") : "bg-zinc-300"
                        }`}
                      />
                      <span dir="auto" className="line-clamp-1">
                        {p.text}
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            </div>
          ))}
        </section>
      )}
    </main>
  );
}

export default function RecordPage() {
  return (
    <Suspense fallback={<main className="mx-auto max-w-5xl px-4 py-10"><p className="text-sm text-zinc-500">Loading…</p></main>}>
      <RecordInner />
    </Suspense>
  );
}
