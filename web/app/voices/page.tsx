"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui";

type Voice = {
  voice_id: string;
  language: string;
  accent: string;
  engine: string;
  status: "loaded" | "unavailable";
  description: string;
};

// Upload a recording of the owner's OWN voice as an English voice's
// reference clip (design change 2026-12-02 — owner request). Voices are
// still the 3 hardcoded ones: nothing here creates a voice, and Urdu is
// refused server-side. Guards: api/reference_upload.py.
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
        setMsg({
          ok: true,
          text: `Added — ${d.duration_s} s, quality ${d.clip?.score?.quality ?? "?"}/100. ${
            active
              ? "It is the best so far, so the voice now uses it."
              : "Another recording scored higher, so that one stays in use."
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
          ? "A 5–20 s clip of your own clear speech (wav, mp3, m4a, opus). It can be English — the Urdu engine copies the voice across languages. Clip length is a trade-off: shorter = faster but sounds less like you (measured: a 4 s clip was 3× faster than 14 s, similarity 0.55 vs 0.76). Around 8–12 s is a good start. Add several; the clearest one is used."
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

// Voices page: the 3 hardcoded voices, with live status from the API
// via the /api/voices proxy. No voice can be created or deleted here
// (PLAN-v2 §2.1); the English voices accept the owner's own recording.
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
  selection: { mode: "auto" | "pinned"; pinned: string | null; active: { clip: string; start_s: number; end_s: number } | null };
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
  return (
    <div className="mt-4 space-y-2 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium text-zinc-900">
          Your recordings ({data.clips.length}) ·{" "}
          {data.selection.mode === "auto" ? "using the best automatically" : "using the one you chose"}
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
            Only Mubashir Ali&apos;s voice, in three variants at most. No other voice can be
            added — you can only upload your own recording for the English voices.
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
      {state === "loading" && voices.length === 0 ? (
        <p className="mt-6 text-sm text-zinc-500">Loading voices…</p>
      ) : (
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {voices.map((v) => {
            const loaded = v.status === "loaded";
            const isUrdu = v.voice_id === "mubashir-ur";
            // The API reports "omnivoice" only when the Urdu engine is installed.
            const urduOff = isUrdu && v.engine !== "omnivoice";
            return (
              <article key={v.voice_id} className="flex flex-col rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
                <div className="flex items-start justify-between gap-2">
                  <h2 className="text-base font-semibold">
                    {v.language === "en-US" ? "English (US)" : v.language === "en-GB" ? "English (British)" : "Urdu"}
                  </h2>
                  <Badge tone={loaded ? "green" : urduOff ? "grey" : "amber"}>
                    {loaded ? "Ready" : urduOff ? "Not installed" : "Unavailable"}
                  </Badge>
                </div>
                <p className="mt-1 font-mono text-xs text-zinc-500">{v.voice_id}</p>
                <p className="mt-2 flex-1 text-sm text-zinc-600">{v.description}</p>
                <dl className="mt-4 space-y-1 border-t border-zinc-100 pt-3 text-xs text-zinc-500">
                  <div className="flex justify-between"><dt>Language</dt><dd>{v.language} ({v.accent})</dd></div>
                  <div className="flex justify-between"><dt>Engine</dt><dd>{v.engine}</dd></div>
                  <div className="flex justify-between"><dt>Status</dt><dd>{v.status}</dd></div>
                </dl>
                {urduOff ? (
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
                    {loaded ? "Use this voice →" : "Unavailable — no recording yet"}
                  </button>
                )}
                {isUrdu && !urduOff && (
                  <p className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber-800">
                    Experimental: intelligible in tests, not yet blind-tested for how much it
                    sounds like you. Slow on a CPU (minutes per sentence).
                  </p>
                )}
                {!urduOff && (
                  <ReferenceUpload
                    voiceId={v.voice_id}
                    needsTranscript={isUrdu}
                    onDone={() => {
                      setRefreshKey((k) => k + 1);
                      void load();
                    }}
                  />
                )}
                {!urduOff && (
                  <Recordings voiceId={v.voice_id} refreshKey={refreshKey} onChange={() => void load()} />
                )}
              </article>
            );
          })}
        </div>
      )}
      {state === "ok" && voices.length === 0 && (
        <p className="mt-6 rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600">
          The API returned no voices. That is unexpected — the API always returns the 3
          hardcoded voices. Check the Health page.
        </p>
      )}
      <p className="mt-6 text-sm text-zinc-600">
        A voice reports <code className="rounded bg-zinc-100 px-1">unavailable</code> until
        its reference recording is on the server — upload one above (what to record:{" "}
        <code className="rounded bg-zinc-100 px-1">docs/recording-scripts/</code>). Urdu
        also needs the optional Urdu engine (see{" "}
        <code className="rounded bg-zinc-100 px-1">docs/URDU-ENGINE.md</code>).
      </p>
    </main>
  );
}
