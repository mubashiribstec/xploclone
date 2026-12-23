"use client";

// Your voice from a phone call (Step 3b): the server keeps only the parts that
// match your recording, as candidates. The call and the other person's speech
// are deleted at once. Nothing is used until you listen and add it.

import { useCallback, useEffect, useState } from "react";
import Player from "@/components/Player";
import { Alert, Button, Field } from "@/components/ui";
import { clock, postJson, readError } from "@/lib/client";

type Candidate = { id: string; duration_s: number; from_s: number; to_s: number; similarity: number };
const MAX_MB = 200; // api/call_candidates.py

export default function CallCandidates({ voiceId, hasRecording, needsTranscript, onAdded }: { voiceId: string; hasRecording: boolean; needsTranscript: boolean; onAdded: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [mine, setMine] = useState(false);
  const [theirs, setTheirs] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "green" | "amber" | "red"; text: string } | null>(null);
  const [items, setItems] = useState<Candidate[]>([]);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const base = `/api/voices/${encodeURIComponent(voiceId)}`;
  const tooBig = file !== null && file.size > MAX_MB * 1048576;

  const load = useCallback(async () => {
    const r = await fetch(`${base}/call-candidates`, { cache: "no-store" }).catch(() => null);
    if (r?.ok) setItems((await r.json()).candidates ?? []);
  }, [base]);
  useEffect(() => void load(), [load]);

  async function upload() {
    if (!file) return;
    setBusy(true);
    setMsg(null);
    const r = await fetch(`${base}/call`, {
      method: "POST",
      headers: { "Content-Type": file.type || "application/octet-stream", "X-Own-Voice-Confirmed": "true", "X-Other-Party-Consent": "true", "X-Upload-Filename": encodeURIComponent(file.name) },
      body: file,
    }).catch(() => null);
    setBusy(false);
    if (!r?.ok) return setMsg({ tone: "red", text: r ? await readError(r) : "Could not reach the server." });
    const d = await r.json();
    const n = d.candidates?.length ?? 0;
    setMsg(
      n > 0
        ? { tone: "green", text: `Found about ${Math.round(d.yours_s)} s of your voice in a call of ${clock(d.call_s)}. Listen, and add the parts that sound like you. The call itself is already deleted.` }
        : { tone: "amber", text: "No part of the call matched your recording clearly enough. Nothing was kept." },
    );
    await load();
  }
  async function accept(c: Candidate) {
    const r = await postJson(`${base}/call-candidates/${c.id}/accept`, { transcript: (texts[c.id] ?? "").trim() }).catch(() => null);
    if (!r?.ok) setMsg({ tone: "red", text: r ? await readError(r) : "Could not reach the server." });
    else {
      const d = await r.json();
      setMsg({ tone: "green", text: `Added to your recordings (quality ${d.clip?.score?.quality ?? "?"} of 100).${d.selection?.active?.clip === d.clip?.id ? " Your voice now uses it." : " The recording in use stays until you switch."}` });
      onAdded();
    }
    await load();
  }
  async function discard(c: Candidate) {
    await fetch(`${base}/call-candidates/${c.id}`, { method: "DELETE" }).catch(() => null);
    await load();
  }

  if (!hasRecording) return <p className="text-sm text-zinc-600">Add one recording of your voice first. It is how you are recognised in the call.</p>;
  return (
    <div className="space-y-3 text-sm">
      <p className="leading-relaxed text-zinc-600">
        Upload a recorded call. Only the parts where you speak are kept; the call and the other person&apos;s voice are deleted at once. Up to 60 minutes and {MAX_MB} MB.
      </p>
      <input
        type="file"
        accept="audio/*,.opus,.ogg,.m4a,.mp3,.wav,.amr,.3gp"
        aria-label="Call recording"
        onChange={(e) => { setFile(e.target.files?.[0] ?? null); setMsg(null); }}
        className="block w-full text-sm text-zinc-600 file:mr-3 file:min-h-9 file:rounded-[10px] file:border file:border-solid file:border-zinc-300 file:bg-white file:px-3 file:text-sm file:font-medium file:text-zinc-800"
      />
      {tooBig && <p role="alert" className="text-red-700">This file is over {MAX_MB} MB.</p>}
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={mine} onChange={(e) => setMine(e.target.checked)} />One of the voices in this call is mine</label>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={theirs} onChange={(e) => setTheirs(e.target.checked)} />The other person agreed to this call being processed</label>
      <Button busy={busy} disabled={!file || tooBig || !mine || !theirs} onClick={() => void upload()}>{busy ? "Finding your voice" : "Find my voice"}</Button>
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {items.length > 0 && (
        <ul className="divide-y divide-zinc-200">
          {items.map((c) => (
            <li key={c.id} className="space-y-2 py-3">
              <p className="text-xs text-zinc-500">From {clock(c.from_s)} to {clock(c.to_s)} of the call · {Math.round(c.similarity * 100)}% match</p>
              <Player src={`${base}/call-candidates/${c.id}/audio`} seconds={c.duration_s} label="this part" />
              {needsTranscript && (
                <Field label="The exact words said in this part">
                  <textarea dir="auto" rows={2} className="input" value={texts[c.id] ?? ""} onChange={(e) => setTexts((t) => ({ ...t, [c.id]: e.target.value.slice(0, 1000) }))} />
                </Field>
              )}
              <div className="flex gap-2">
                <Button size="sm" disabled={needsTranscript && !(texts[c.id] ?? "").trim()} onClick={() => void accept(c)}>Add to my recordings</Button>
                <Button size="sm" variant="ghost" onClick={() => void discard(c)}>Discard</Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
