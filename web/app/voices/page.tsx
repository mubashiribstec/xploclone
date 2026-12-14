"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui";
import EngineMatrix from "@/components/EngineMatrix";
import CallCandidates from "@/components/CallCandidates";

type Voice = {
  voice_id: string;
  language: string;
  accent: string;
  engine: string;
  status: "loaded" | "unavailable" | "needs_consent";
  description: string;
  variant: "en-us" | "en-gb" | "ur";
  person: string;
  label: string;
  builtin: boolean;
  consent: boolean;
  mine?: boolean;
  can_delete?: boolean;
  // Why it cannot be used: no_recording | needs_consent | engine_* | urdu_*.
  reason?: string | null;
};

// Upload a recording of YOUR OWN voice as a reference clip (2026-12-02;
// since 2026-12-03 every person has their own voices). Guards:
// api/reference_upload.py and api/access.py.
function ReferenceUpload({
  voiceId,
  onDone,
  needsTranscript = false,
}: {
  voiceId: string;
  onDone: () => void;
  needsTranscript?: boolean;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [transcript, setTranscript] = useState("");
  const [own, setOwn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [inputKey, setInputKey] = useState(0); // remount clears the chosen file

  async function upload() {
    if (!file || !own || (needsTranscript && !transcript.trim())) return;
    setBusy(true);
    setMsg(null);
    try {
      const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}/reference`, {
        method: "PUT",
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "X-Own-Voice-Confirmed": "true",
          "X-Upload-Filename": encodeURIComponent(file.name),
          ...(needsTranscript ? { "X-Reference-Transcript": encodeURIComponent(transcript.trim()) } : {}),
        },
        body: file,
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok) {
        const active = d.selection?.active?.clip === d.clip?.id;
        const suggested = d.selection?.suggested?.clip === d.clip?.id;
        setMsg({
          ok: true,
          text: `Added — ${d.duration_s} s, quality ${d.clip?.score?.quality ?? "?"}/100. ${
            active
              ? "It is this voice's first recording, so the voice uses it."
              : suggested
                ? "It scores higher than the recording in use. The voice does NOT change by itself — press \"Use it\" below if you want it."
                : "The recording in use stays (it scores the same or higher)."
          }`,
        });
        setFile(null);
        setOwn(false);
        setTranscript("");
        setInputKey((k) => k + 1);
        onDone();
      } else {
        const message = typeof d.detail === "string" ? d.detail : d.detail?.message;
        setMsg({ ok: false, text: message ?? `Upload failed (HTTP ${res.status}).` });
      }
    } catch {
      setMsg({ ok: false, text: "Upload failed — could not reach the server." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-4 space-y-2 rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-700">
      <p className="font-medium text-zinc-900">Upload your recording</p>
      <p className="text-zinc-600">
        {needsTranscript
          ? "A 5–20 s clip of your own clear speech (wav, mp3, m4a, opus). It can be English — the Urdu engine copies the voice across languages. Clip length is a trade-off: the engine re-reads the whole clip for every word, so a shorter clip is faster and needs less memory but sounds less like you (measured on a 2-core CPU: 14 s clip 358 s per sentence and 5.9 GB RAM, similarity 0.78; 6.6 s clip 213 s, 3.6 GB, 0.61). About 10–12 s is a good balance. Add several; the clearest one is used."
          : "Your own clear speech (wav, mp3, m4a, opus; up to 5 min, 25 MB). Add several: the clearest 15 s across all of them is used automatically — that is all the voice engine reads."}
      </p>
      <input
        key={inputKey}
        type="file"
        accept="audio/*,.opus,.ogg,.m4a,.mp3,.wav"
        aria-label={`Recording for ${voiceId}`}
        onChange={(e) => {
          setFile(e.target.files?.[0] ?? null);
          setMsg(null);
        }}
        className="block w-full text-xs file:mr-3 file:rounded-md file:border-0 file:bg-zinc-900 file:px-3 file:py-1.5 file:text-white"
      />
      {needsTranscript && (
        <label className="block">
          <span className="mb-1 block text-zinc-700">
            What you say in this recording — the exact words, in its language:
          </span>
          <textarea
            dir="auto"
            rows={3}
            value={transcript}
            onChange={(e) => setTranscript(e.target.value.slice(0, 1000))}
            aria-label={`Transcript for ${voiceId}`}
            className="w-full rounded-md border border-zinc-300 bg-white p-2 text-xs"
          />
        </label>
      )}
      <label className="flex items-start gap-2">
        <input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} className="mt-0.5" />
        <span>This recording is my own voice.</span>
      </label>
      <button
        type="button"
        onClick={() => void upload()}
        disabled={!file || !own || busy || (needsTranscript && !transcript.trim())}
        className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 font-medium text-zinc-800 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-40"
      >
        {busy ? "Uploading…" : "Upload recording"}
      </button>
      {msg && (
        <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "text-green-700" : "text-red-700"}>
          {msg.text}
        </p>
      )}
    </div>
  );
}

// Voices page: the logged-in person's voices (the owner's built-in ones,
// or a team member's own), with live status. A new voice is unusable until
// its consent statement is recorded on the Record page.
type Clip = {
  id: string;
  original_name: string;
  uploaded_at: number;
  duration_s: number;
  best_start_s: number;
  best_end_s: number;
  transcript: string;
  score: { quality: number; snr_db: number; clipped_pct: number; longest_pause_s: number; speech_ratio: number };
};
type ClipList = {
  clips: Clip[];
  selection: {
    mode: "auto" | "pinned";
    pinned: string | null;
    active: { clip: string; start_s: number; end_s: number; quality?: number; since?: number } | null;
    // A cleaner recording is only OFFERED, never switched to silently (ND-P1).
    suggested?: { clip: string; quality: number; active_quality: number } | null;
    previous_active?: { clip: string; until: number }[];
  };
};

function qualityLabel(q: number): { text: string; tone: "green" | "amber" | "red" } {
  if (q >= 60) return { text: "Good", tone: "green" };
  if (q >= 35) return { text: "OK", tone: "amber" };
  return { text: "Poor", tone: "red" };
}

// The owner's recordings for one voice: scores, which one is in use, and
// controls to listen, pin ("use this one"), go back to automatic, or delete.
function Recordings({ voiceId, refreshKey, onChange }: { voiceId: string; refreshKey: number; onChange: () => void }) {
  const [data, setData] = useState<ClipList | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    const res = await fetch(`/api/voices/${voiceId}/clips`);
    if (res.ok) setData((await res.json()) as ClipList);
  }, [voiceId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  async function act(url: string, init: RequestInit) {
    setBusy(true);
    setErr("");
    const res = await fetch(url, init);
    if (res.ok) {
      setData((await res.json()) as ClipList);
      onChange();
    } else {
      const d = await res.json().catch(() => ({}));
      setErr(d?.detail?.message ?? `Failed (HTTP ${res.status}).`);
    }
    setBusy(false);
  }

  if (!data || data.clips.length === 0) return null;
  const activeId = data.selection.active?.clip;
  const suggested = data.selection.suggested;
  const suggestedClip = suggested ? data.clips.find((c) => c.id === suggested.clip) : undefined;
  return (
    <div className="mt-4 space-y-2 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium text-zinc-900">
          Your recordings ({data.clips.length}) ·{" "}
          {data.selection.mode === "auto" ? "automatic (changes only when you accept)" : "using the one you pinned"}
        </p>
        {data.selection.mode === "pinned" && (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void act(`/api/voices/${voiceId}/selection`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ mode: "auto" }),
              })
            }
            className="rounded-md border border-zinc-300 bg-white px-2 py-1 font-medium text-zinc-700 hover:bg-zinc-50"
          >
            Back to automatic
          </button>
        )}
      </div>
      {suggested && suggestedClip && (
        <div className="rounded-md border border-indigo-200 bg-indigo-50 p-2 text-indigo-900">
          <p>
            A cleaner recording is available: <strong>{suggestedClip.original_name || "recording"}</strong>{" "}
            (quality {suggested.quality} vs {suggested.active_quality} in use). Cleaner is not always
            more like you — listen first. The voice changes only if you press Use it.
          </p>
          <audio controls preload="none" src={`/api/voices/${voiceId}/clips/${suggested.clip}/audio`} className="mt-1 h-8 w-full" />
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void act(`/api/voices/${voiceId}/selection`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ mode: "accept" }),
              })
            }
            className="mt-1 rounded-md bg-indigo-600 px-2 py-1 font-medium text-white hover:bg-indigo-700"
          >
            Use it
          </button>
        </div>
      )}
      {data.selection.active && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 p-2 text-emerald-900">
          In use: {data.selection.active.start_s.toFixed(1)}–{data.selection.active.end_s.toFixed(1)} s of the
          marked recording.
          <audio controls preload="none" src={`/api/voices/${voiceId}/clips/active/audio?v=${activeId}`} className="mt-1 h-8 w-full" />
        </div>
      )}
      <ul className="space-y-2">
        {data.clips.map((c) => {
          const q = qualityLabel(c.score.quality);
          const inUse = c.id === activeId;
          return (
            <li key={c.id} className={`rounded-md border p-2 ${inUse ? "border-emerald-400" : "border-zinc-200"}`}>
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="truncate font-medium text-zinc-800" title={c.original_name}>
                  {c.original_name || "recording"}
                </span>
                <span className="flex items-center gap-1">
                  {inUse && <Badge tone="green">In use</Badge>}
                  <Badge tone={q.tone}>
                    {q.text} · {c.score.quality}
                  </Badge>
                </span>
              </div>
              <p className="mt-1 text-zinc-500">
                {c.duration_s} s · noise gap {c.score.snr_db} dB
                {c.score.clipped_pct > 0.1 ? ` · ${c.score.clipped_pct}% clipped (too loud)` : ""}
                {c.score.longest_pause_s > 1.5 ? ` · ${c.score.longest_pause_s} s pause` : ""}
              </p>
              {c.transcript && (
                <p dir="auto" className="mt-1 italic text-zinc-600">
                  “{c.transcript}”
                </p>
              )}
              <audio controls preload="none" src={`/api/voices/${voiceId}/clips/${c.id}/audio`} className="mt-1 h-8 w-full" />
              <div className="mt-1 flex gap-2">
                {!(inUse && data.selection.mode === "pinned") && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void act(`/api/voices/${voiceId}/selection`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ mode: "pinned", clip_id: c.id }),
                      })
                    }
                    className="rounded-md border border-zinc-300 bg-white px-2 py-1 font-medium text-zinc-700 hover:bg-zinc-50"
                  >
                    Use this one
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    if (window.confirm("Delete this recording from the server?")) {
                      void act(`/api/voices/${voiceId}/clips/${c.id}`, { method: "DELETE" });
                    }
                  }}
                  className="rounded-md border border-zinc-300 bg-white px-2 py-1 font-medium text-red-700 hover:bg-red-50"
                >
                  Delete
                </button>
              </div>
            </li>
          );
        })}
      </ul>
      {err && (
        <p role="alert" className="text-red-700">
          {err}
        </p>
      )}
    </div>
  );
}

const VARIANTS = [
  { id: "en-us", label: "English (US)" },
  { id: "en-gb", label: "English (British)" },
  { id: "ur", label: "Urdu (experimental)" },
];

function AddVoice({ onAdded }: { onAdded: (voiceId: string) => void }) {
  const [person, setPerson] = useState("");
  const [variant, setVariant] = useState("en-us");
  const [own, setOwn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function add() {
    setBusy(true);
    setErr("");
    try {
      const res = await fetch("/api/voices", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ person: person.trim(), variant }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok) {
        setPerson("");
        setOwn(false);
        onAdded(d.voice_id);
      } else {
        setErr(d?.detail?.message ?? `Could not add the voice (HTTP ${res.status}).`);
      }
    } catch {
      setErr("Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mt-6 rounded-2xl border border-indigo-200 bg-indigo-50/60 p-5">
      <h2 className="text-base font-semibold">Add a voice — your own</h2>
      <p className="mt-1 text-sm text-zinc-600">
        One voice per language and accent. Only you can use the voices you add. Next step:
        the Record page, where you first read a short consent statement, then the prompts.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block font-medium">Your name</span>
          <input
            value={person}
            onChange={(e) => setPerson(e.target.value.slice(0, 60))}
            placeholder="e.g. Ali Khan"
            className="w-56 rounded-lg border border-zinc-300 bg-white p-2 text-sm"
          />
        </label>
        <label className="text-sm">
          <span className="mb-1 block font-medium">Language</span>
          <select
            value={variant}
            onChange={(e) => setVariant(e.target.value)}
            className="rounded-lg border border-zinc-300 bg-white p-2 text-sm"
          >
            {VARIANTS.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} />
          This will be my own voice
        </label>
        <button
          type="button"
          onClick={() => void add()}
          disabled={busy || !own || person.trim().length < 2}
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? "Adding…" : "Add voice"}
        </button>
      </div>
      {err && (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {err}
        </p>
      )}
    </section>
  );
}

export default function VoicesPage() {
  const router = useRouter();
  const [voices, setVoices] = useState<Voice[]>([]);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [error, setError] = useState("");
  const [checkedAt, setCheckedAt] = useState("");
  const [refreshKey, setRefreshKey] = useState(0); // bump: recordings lists reload

  const load = useCallback(async () => {
    setState("loading");
    setError("");
    try {
      const res = await fetch("/api/voices");
      if (!res.ok) throw new Error(`API returned ${res.status}`);
      const d = await res.json();
      setVoices((d.voices ?? []) as Voice[]);
      setState("ok");
      setCheckedAt(new Date().toLocaleString());
    } catch {
      setVoices([]);
      setState("error");
      setError("Could not reach the API. Is the API server running? Check the Health page, then retry.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Voices</h1>
          <p className="mt-1 text-sm text-zinc-600">
            Your voices. Each voice is used only by the person it belongs to — nobody else,
            the owner included, can generate with it.
          </p>
        </div>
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
      <AddVoice onAdded={(id) => router.push(`/record?voice=${encodeURIComponent(id)}`)} />
      {state === "loading" && voices.length === 0 ? (
        <p className="mt-6 text-sm text-zinc-500">Loading voices…</p>
      ) : (
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {voices.map((v) => {
            const loaded = v.status === "loaded";
            const needsConsent = v.status === "needs_consent";
            const isUrdu = v.variant === "ur";
            // The API reports "omnivoice" only when the Urdu engine is installed.
            const urduOff = isUrdu && v.engine !== "omnivoice";
            return (
              <article key={v.voice_id} className="flex flex-col rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
                <div className="flex items-start justify-between gap-2">
                  <h2 className="text-base font-semibold">
                    {v.person ? `${v.person} — ` : ""}
                    {v.label}
                  </h2>
                  <Badge tone={loaded ? "green" : urduOff ? "grey" : "amber"}>
                    {loaded
                      ? "Ready"
                      : urduOff
                        ? "Not installed"
                        : needsConsent
                          ? "Needs consent"
                          : v.reason === "no_recording"
                            ? "No recording yet"
                            : v.reason?.startsWith("engine_") || v.reason?.startsWith("urdu_engine_")
                              ? "Engine not ready"
                              : "Unavailable"}
                  </Badge>
                </div>
                <p className="mt-1 font-mono text-xs text-zinc-500">{v.voice_id}</p>
                <p className="mt-2 flex-1 text-sm text-zinc-600">{v.description}</p>
                <dl className="mt-4 space-y-1 border-t border-zinc-100 pt-3 text-xs text-zinc-500">
                  <div className="flex justify-between"><dt>Language</dt><dd>{v.language} ({v.accent})</dd></div>
                  <div className="flex justify-between"><dt>Engine</dt><dd>{v.engine}</dd></div>
                  <div className="flex justify-between"><dt>Status</dt><dd>{v.status}</dd></div>
                </dl>
                <div className="mt-3 flex gap-2">
                  <a
                    href={`/record?voice=${encodeURIComponent(v.voice_id)}`}
                    className="flex-1 rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-center text-sm font-medium text-indigo-800 hover:bg-indigo-100"
                  >
                    {needsConsent ? "Record consent →" : "Record prompts →"}
                  </a>
                  {v.can_delete && !v.builtin && (
                    <button
                      type="button"
                      onClick={async () => {
                        if (!window.confirm(`Delete ${v.person} — ${v.label}, with all its recordings and generated audio?`)) return;
                        const res = await fetch(`/api/voices/${encodeURIComponent(v.voice_id)}`, { method: "DELETE" });
                        if (!res.ok) {
                          const d = await res.json().catch(() => ({}));
                          window.alert(d?.detail?.message ?? `Delete failed (HTTP ${res.status}).`);
                        }
                        void load();
                      }}
                      className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-50"
                    >
                      Delete
                    </button>
                  )}
                </div>
                {needsConsent ? (
                  <p className="mt-4 rounded-lg bg-amber-50 p-3 text-xs text-amber-800">
                    This voice cannot be used yet. On the Record page, read the consent
                    statement first (about 10 seconds) — then upload or record your voice.
                  </p>
                ) : urduOff ? (
                  <p className="mt-4 rounded-lg bg-zinc-100 p-3 text-xs text-zinc-600">
                    The Urdu engine is not installed. On the server run{" "}
                    <code>bash install.sh --lan --urdu</code> (needs about 4.5 GB more RAM and
                    6 GB disk; its model is licensed for non-commercial use only).
                  </p>
                ) : (
                  <button
                    type="button"
                    onClick={() => router.push(`/?voice=${encodeURIComponent(v.voice_id)}`)}
                    disabled={!loaded}
                    title={loaded ? `Use ${v.voice_id} in Generate` : "Unavailable — no reference recording on the server yet."}
                    className="mt-4 w-full rounded-lg bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {loaded
                      ? "Use this voice →"
                      : v.reason === "no_recording"
                        ? "No recording yet — record or upload one below"
                        : "Not ready — see the Health page"}
                  </button>
                )}
                {isUrdu && !urduOff && (
                  <p className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber-800">
                    Experimental: intelligible in tests, not yet blind-tested for how much it
                    sounds like you. Slow on a CPU (minutes per sentence).
                  </p>
                )}
                {!urduOff && !needsConsent && (
                  <ReferenceUpload
                    voiceId={v.voice_id}
                    needsTranscript={isUrdu}
                    onDone={() => {
                      setRefreshKey((k) => k + 1);
                      void load();
                    }}
                  />
                )}
                {!urduOff && !needsConsent && (
                  <Recordings voiceId={v.voice_id} refreshKey={refreshKey} onChange={() => void load()} />
                )}
                {!urduOff && !needsConsent && (
                  <CallCandidates
                    voiceId={v.voice_id}
                    hasRecording={v.reason !== "no_recording"}
                    needsTranscript={isUrdu}
                    onAdded={() => {
                      setRefreshKey((k) => k + 1);
                      void load();
                    }}
                  />
                )}
              </article>
            );
          })}
        </div>
      )}
      {state === "ok" && voices.length === 0 && (
        <p className="mt-6 rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600">
          You have no voices yet. Add one above, then record it on the Record page.
        </p>
      )}
      <p className="mt-6 text-sm text-zinc-600">
        A voice reports <code className="rounded bg-zinc-100 px-1">unavailable</code> until
        it has a recording — record prompts on the Record page (then &quot;Use my takes as
        the voice&quot;) or upload a recording above. Urdu also needs the optional Urdu
        engine (see{" "}
        <code className="rounded bg-zinc-100 px-1">docs/URDU-ENGINE.md</code>).
      </p>
      <EngineMatrix />
    </main>
  );
}
