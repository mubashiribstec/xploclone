"use client";

// Your voice from a call recording (Step 3b, 2026-12-14). Upload a recorded
// call; the server finds the parts where YOU speak (matched against this
// voice's existing recording) and keeps them as candidates. The call itself
// and the other person's speech are never stored. Nothing is used until you
// listen and press "Add as a recording".

import { useCallback, useEffect, useState } from "react";

type Candidate = { id: string; duration_s: number; from_s: number; to_s: number; similarity: number };

function mmss(s: number): string {
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

export default function CallCandidates({
  voiceId,
  hasRecording,
  needsTranscript,
  onAdded,
}: {
  voiceId: string;
  hasRecording: boolean;
  needsTranscript: boolean;
  onAdded: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [mine, setMine] = useState(false);
  const [theirs, setTheirs] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [items, setItems] = useState<Candidate[]>([]);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const base = `/api/voices/${encodeURIComponent(voiceId)}`;

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${base}/call-candidates`, { cache: "no-store" });
      if (r.ok) setItems(((await r.json()).candidates ?? []) as Candidate[]);
    } catch {}
  }, [base]);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  async function upload() {
    if (!file || !mine || !theirs) return;
    setBusy(true);
    setMsg(null);
    try {
      const r = await fetch(`${base}/call`, {
        method: "POST",
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "X-Own-Voice-Confirmed": "true",
          "X-Other-Party-Consent": "true",
          "X-Upload-Filename": encodeURIComponent(file.name),
        },
        body: file,
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        const n = d.candidates?.length ?? 0;
        setMsg({
          ok: n > 0,
          text:
            n > 0
              ? `Found about ${Math.round(d.yours_s)} s of your voice in a ${mmss(d.call_s)} call → ${n} candidate${n > 1 ? "s" : ""}. The call and the other person's speech were not kept. Listen, then add the ones that sound like you.`
              : `No part of the call matched your recording clearly enough (${(d.notes ?? []).join("; ")}). Nothing was kept.`,
        });
        setFile(null);
        await load();
      } else {
        const m = typeof d.detail === "string" ? d.detail : d.detail?.message;
        setMsg({ ok: false, text: m ?? `Failed (HTTP ${r.status}).` });
      }
    } catch {
      setMsg({ ok: false, text: "Could not reach the server." });
    } finally {
      setBusy(false);
    }
  }

  async function accept(c: Candidate) {
    const transcript = (texts[c.id] ?? "").trim();
    if (needsTranscript && !transcript) return;
    const r = await fetch(`${base}/call-candidates/${c.id}/accept`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok) {
      const suggested = d.selection?.suggested?.clip === d.clip?.id;
      const active = d.selection?.active?.clip === d.clip?.id;
      setMsg({
        ok: true,
        text: `Added as a recording (quality ${d.clip?.score?.quality ?? "?"}/100). ${
          active ? "The voice uses it." : suggested ? "It scores higher — press \"Use it\" above to switch." : "The recording in use stays."
        }`,
      });
      onAdded();
    } else {
      setMsg({ ok: false, text: d.detail?.message ?? `Failed (HTTP ${r.status}).` });
    }
    await load();
  }

  async function remove(c: Candidate) {
    await fetch(`${base}/call-candidates/${c.id}`, { method: "DELETE" });
    await load();
  }

  return (
    <div className="mt-4 rounded-lg border border-zinc-200 bg-white p-3 text-xs text-zinc-700">
      <button type="button" onClick={() => setOpen((o) => !o)} className="font-medium text-zinc-900" aria-expanded={open}>
        {open ? "▾" : "▸"} From a call recording
      </button>
      {open && (
        <div className="mt-2 space-y-2">
          <p className="text-zinc-600">
            Upload a recorded phone call between you and someone else. The server finds the parts where
            you speak by comparing them with this voice&apos;s recording, and keeps only those, as
            candidates. The call and the other person&apos;s speech are deleted at once and are never
            used. Phone-quality calls give fewer, rougher candidates than a recording made here.
          </p>
          {!hasRecording ? (
            <p className="rounded bg-amber-50 p-2 text-amber-800">
              Add a recording of your voice first (record or upload above): it is how your voice is
              recognised in the call.
            </p>
          ) : (
            <>
              <input
                type="file"
                accept="audio/*,.opus,.ogg,.m4a,.mp3,.wav,.amr,.3gp"
                aria-label={`Call recording for ${voiceId}`}
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="block w-full text-xs file:mr-3 file:rounded-md file:border-0 file:bg-zinc-900 file:px-3 file:py-1.5 file:text-white"
              />
              <label className="flex items-start gap-2">
                <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} />
                <span>One of the voices in this call is mine.</span>
              </label>
              <label className="flex items-start gap-2">
                <input type="checkbox" checked={theirs} onChange={(e) => setTheirs(e.target.checked)} />
                <span>The other person agreed to this call being processed.</span>
              </label>
              <button
                type="button"
                disabled={!file || !mine || !theirs || busy}
                onClick={() => void upload()}
                className="rounded-md bg-zinc-900 px-3 py-1.5 text-white disabled:opacity-40"
              >
                {busy ? "Finding your voice…" : "Find my voice in this call"}
              </button>
            </>
          )}
          {msg && <p className={msg.ok ? "text-emerald-700" : "text-amber-800"}>{msg.text}</p>}
          {items.length > 0 && (
            <ul className="space-y-2">
              {items.map((c) => (
                <li key={c.id} className="rounded border border-zinc-200 p-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>
                      {c.duration_s} s · from {mmss(c.from_s)}–{mmss(c.to_s)} of the call · match {Math.round(c.similarity * 100)}%
                    </span>
                    <span className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => void accept(c)}
                        disabled={needsTranscript && !(texts[c.id] ?? "").trim()}
                        className="rounded border border-emerald-600 px-2 py-1 text-emerald-700 disabled:opacity-40"
                      >
                        Add as a recording
                      </button>
                      <button type="button" onClick={() => void remove(c)} className="rounded border border-zinc-300 px-2 py-1">
                        Discard
                      </button>
                    </span>
                  </div>
                  <audio controls preload="none" src={`${base}/call-candidates/${c.id}/audio`} className="mt-2 w-full" />
                  {needsTranscript && (
                    <textarea
                      dir="auto"
                      rows={2}
                      placeholder="Urdu needs the exact words said in this part"
                      value={texts[c.id] ?? ""}
                      onChange={(e) => setTexts((t) => ({ ...t, [c.id]: e.target.value.slice(0, 1000) }))}
                      className="mt-2 w-full rounded border border-zinc-300 p-1"
                    />
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
