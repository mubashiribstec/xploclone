"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Player from "@/components/Player";
import { Icon } from "@/components/Icon";
import { Alert, Badge, Button, Card, Disclosure, Empty, LinkButton, Page, Skeleton, buttonClass } from "@/components/ui";
import { clock, voiceTitle } from "@/lib/client";
import { useVoices } from "@/lib/use-voices";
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
  const { voices, state: voicesState } = useVoices();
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
  const [building, setBuilding] = useState(false);
  const rec = useRef<WavRecorder | null>(null);
  const startedAt = useRef(0);

  useEffect(() => {
    setMicBlocked(micUnavailableReason());
    return () => rec.current?.close();
  }, []);
  const wanted = params.get("voice");
  useEffect(() => {
    if (!voices.length || voices.some((v) => v.voice_id === voiceId)) return;
    setVoiceId((voices.find((v) => v.voice_id === wanted) ?? voices[0]).voice_id);
  }, [voices, voiceId, wanted]);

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
      if (prompt.consent) setInfo("Consent recorded. This voice can now be used. Carry on with the next lines.");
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
            (d.status === "loaded" ? "The voice is ready: try it on the Generate page." : "See the Voices page for its status."),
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

  const takesUrl = `/api/voices/${encodeURIComponent(voiceId)}/takes`;
  return (
    <Page
      narrow
      title="Record"
      intro="Read each line in your normal voice. Every take is saved at once."
      actions={
        voices.length > 0 && (
          <select aria-label="Voice" className="input !w-auto max-w-full" value={voiceId} disabled={recording || saving} onChange={(e) => setVoiceId(e.target.value)}>
            {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{voiceTitle(v)}</option>)}
          </select>
        )
      }
    >
      {voicesState === "error" && <Alert>The voice server is not answering. See the Status page.</Alert>}
      {voicesState === "loading" && voices.length === 0 && <Skeleton rows={2} />}
      {voicesState === "ok" && voices.length === 0 && (
        <Empty icon="record" title="Add a voice first">
          <LinkButton href="/voices" variant="primary" className="mt-4">Go to Voices</LinkButton>
        </Empty>
      )}
      <div className="space-y-5">
        {micBlocked && (
          <Alert tone="amber">
            <strong>The browser blocks the microphone on this address.</strong> Open the secure one instead,{" "}
            <code>https://&lt;server-ip&gt;:3443</code>, and accept the certificate warning once. Or record on your phone and upload the file on the Voices page.
          </Alert>
        )}

        {prompt && (
          <section aria-label="Prompt" className="card p-5 sm:p-7">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-500">
              <span>{prompt.section}</span>
              <span className="flex items-center gap-2 tabular-nums">
                {prompt.take && <Badge tone={prompt.take.warnings.length ? "amber" : "green"}>{prompt.take.warnings.length ? "Check this take" : "Recorded"}</Badge>}
                {idx + 1} of {prompts.length}
              </span>
            </div>
            <p dir={urdu ? "rtl" : "ltr"} lang={urdu ? "ur" : "en"} className={`mt-5 font-medium text-zinc-900 ${urdu ? "text-2xl leading-[2.4] sm:text-3xl sm:leading-[2.4]" : prompt.kind === "long" ? "text-lg leading-relaxed" : "text-2xl leading-relaxed"}`}>
              {prompt.text}
            </p>
            {prompt.roman && <p className="mt-2 text-sm italic text-zinc-500">{prompt.roman}</p>}
            {prompt.note && <p className="mt-3 text-sm text-zinc-600">{prompt.note}</p>}
            {prompt.consent && (
              <p className="mt-4 text-sm text-indigo-700">This is your consent, kept as proof that you agreed.{consentDone ? "" : " The voice stays locked until you record it."}</p>
            )}

            <label className="mt-6 flex items-start gap-2 text-sm text-zinc-700">
              <input type="checkbox" className="mt-0.5" checked={own} onChange={(e) => setOwn(e.target.checked)} />
              I am {voice?.person || "the owner of this voice"}, recording my own voice
            </label>
            <div className="mt-4 flex flex-col gap-4 sm:flex-row sm:items-center">
              {recording ? (
                <Button variant="dangerSolid" size="lg" className="sm:w-48" onClick={() => void stopAndSave()}>
                  <span aria-hidden="true" className="h-3 w-3 rounded-[3px] bg-current" />
                  Stop <span className="tabular-nums">{elapsed.toFixed(1)} s</span>
                </Button>
              ) : (
                <Button variant="primary" size="lg" icon="record" className="sm:w-48" busy={saving} disabled={!own || Boolean(micBlocked) || Boolean(locked)} onClick={() => void startRec()}>
                  {saving ? "Saving" : prompt.take ? "Record again" : "Record"}
                </Button>
              )}
              <div className="min-w-0 flex-1">
                {level === null && !micBlocked ? (
                  <Button size="sm" variant="ghost" onClick={() => void openMic()}>Test my microphone first</Button>
                ) : (
                  <LevelMeter level={level} recording={recording} />
                )}
              </div>
            </div>
            {locked && <p className="mt-3 text-sm text-amber-800">Record the consent statement, line 1, first.</p>}
            {err && <div className="mt-4"><Alert>{err}</Alert></div>}

            {prompt.take && !recording && (
              <div className="mt-6 border-t border-zinc-200 pt-4">
                <Player src={`${takesUrl}/${encodeURIComponent(prompt.id)}/audio?t=${prompt.take.recorded_at}`} seconds={prompt.take.duration_s} label="your take" />
                {prompt.take.warnings.length > 0 ? (
                  <ul className="mt-2 list-disc pl-5 text-sm text-amber-800">{prompt.take.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
                ) : (
                  <p className="mt-2 text-xs text-zinc-500">Clean take, quality {prompt.take.score.quality} of 100.</p>
                )}
              </div>
            )}

            <div className="mt-6 flex items-center justify-between gap-2 border-t border-zinc-200 pt-4">
              <Button disabled={idx === 0 || recording || saving} onClick={() => setIdx((i) => Math.max(0, i - 1))}>Previous</Button>
              <label className="hidden items-center gap-2 text-sm text-zinc-600 sm:flex">
                <input type="checkbox" checked={autoNext} onChange={(e) => setAutoNext(e.target.checked)} />
                Next line after a clean take
              </label>
              <Button disabled={idx >= prompts.length - 1 || recording || saving} onClick={() => setIdx((i) => Math.min(prompts.length - 1, i + 1))}>Next</Button>
            </div>
          </section>
        )}
        {err && !prompt && <Alert>{err}</Alert>}
        {info && <Alert tone="green">{info}</Alert>}

        {summary && (
          <Card title="Your progress" aside={<span className="text-sm tabular-nums text-zinc-500">{summary.prompts_recorded} of {summary.prompts_total} lines, {clock(summary.recorded_seconds)}</span>}>
            <div className="h-2 overflow-hidden rounded-full bg-zinc-200" role="progressbar" aria-label="Recorded" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
              <div className="h-full rounded-full bg-emerald-500" style={{ width: `${pct}%` }} />
            </div>
            <p className="mt-3 text-sm leading-relaxed text-zinc-600">
              A handful of clean takes is enough: the best 15 to 20 seconds become your voice.
              {summary.with_warnings > 0 && ` ${summary.with_warnings} take${summary.with_warnings === 1 ? " needs" : "s need"} a second try.`}
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Button variant="primary" busy={building} disabled={!consentDone || recording || summary.prompts_recorded === 0} onClick={() => void useAsVoice()}>Use my takes as the voice</Button>
              {summary.prompts_recorded > 0 && (
                <a href={`${takesUrl}/export`} className={buttonClass("secondary")} title="All takes with their texts, for training a model elsewhere"><Icon name="download" size={16} />Download all takes</a>
              )}
            </div>
          </Card>
        )}

        {sections.length > 0 && (
          <Card label="All lines">
            <Disclosure title="All lines">
              <div className="space-y-5">
                {sections.map((s) => (
                  <div key={s.name}>
                    <h3 className="text-sm font-medium text-zinc-900">{s.name}</h3>
                    <ol className="mt-1">
                      {s.items.map(({ p, i }) => (
                        <li key={p.id}>
                          <button
                            type="button"
                            disabled={recording || saving}
                            aria-current={i === idx ? "true" : undefined}
                            onClick={() => { setIdx(i); window.scrollTo({ top: 0, behavior: "smooth" }); }}
                            className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-zinc-50 ${i === idx ? "bg-indigo-50" : ""}`}
                          >
                            <span className={`h-2 w-2 shrink-0 rounded-full ${p.take ? (p.take.warnings.length ? "bg-amber-500" : "bg-emerald-500") : "bg-zinc-300"}`} />
                            <span className="sr-only">{p.take ? (p.take.warnings.length ? "recorded, check:" : "recorded:") : "not recorded:"}</span>
                            <span dir="auto" className="line-clamp-1 min-w-0 flex-1">{p.text}</span>
                          </button>
                        </li>
                      ))}
                    </ol>
                  </div>
                ))}
              </div>
            </Disclosure>
          </Card>
        )}
        {prompt && <p className="hidden text-center text-xs text-zinc-500 sm:block">The space bar starts and stops the recording.</p>}
      </div>
    </Page>
  );
}

export default function RecordPage() {
  return (
    <Suspense fallback={<Page narrow title="Record">{null}</Page>}>
      <RecordInner />
    </Suspense>
  );
}
