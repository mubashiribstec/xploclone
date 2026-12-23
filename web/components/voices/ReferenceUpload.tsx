"use client";

import { useState } from "react";
import { Alert, Button, Field } from "@/components/ui";
import { readError } from "@/lib/client";

const MAX_MB = 25; // api/reference_upload.py

/** Add a recording of your own voice from a file. */
export default function ReferenceUpload({ voiceId, needsTranscript, onDone }: { voiceId: string; needsTranscript: boolean; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [transcript, setTranscript] = useState("");
  const [own, setOwn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [inputKey, setInputKey] = useState(0); // a new key empties the file box
  const tooBig = file !== null && file.size > MAX_MB * 1048576;

  async function upload() {
    if (!file) return;
    setBusy(true);
    setMsg(null);
    const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}/reference`, {
      method: "PUT",
      headers: {
        "Content-Type": file.type || "application/octet-stream",
        "X-Own-Voice-Confirmed": "true",
        "X-Upload-Filename": encodeURIComponent(file.name),
        ...(needsTranscript ? { "X-Reference-Transcript": encodeURIComponent(transcript.trim()) } : {}),
      },
      body: file,
    }).catch(() => null);
    setBusy(false);
    if (!res?.ok) return setMsg({ ok: false, text: res ? await readError(res) : "Could not reach the server." });
    const d = await res.json();
    const active = d.selection?.active?.clip === d.clip?.id;
    const better = d.selection?.suggested?.clip === d.clip?.id;
    setMsg({
      ok: true,
      text: `Added ${d.duration_s} s, quality ${d.clip?.score?.quality ?? "?"} of 100. ${
        active ? "Your voice now uses it." : better ? "It is cleaner than the one in use. Open Recordings to compare them and switch." : "The recording in use stays."
      }`,
    });
    setFile(null);
    setOwn(false);
    setTranscript("");
    setInputKey((k) => k + 1);
    onDone();
  }

  return (
    <div className="space-y-3 text-sm">
      <p className="leading-relaxed text-zinc-600">
        {needsTranscript
          ? "10 to 12 seconds of clear speech works best (20 at most). It can be in English: the Urdu engine carries the voice over. Longer clips sound a little closer to you but take longer."
          : `Clear speech, up to 5 minutes and ${MAX_MB} MB. A WhatsApp voice note is fine. The clearest 15 seconds are used.`}
      </p>
      <input
        key={inputKey}
        type="file"
        accept="audio/*,.opus,.ogg,.m4a,.mp3,.wav"
        aria-label="Audio file"
        onChange={(e) => { setFile(e.target.files?.[0] ?? null); setMsg(null); }}
        className="block w-full text-sm text-zinc-600 file:mr-3 file:min-h-9 file:rounded-[10px] file:border file:border-solid file:border-zinc-300 file:bg-white file:px-3 file:text-sm file:font-medium file:text-zinc-800"
      />
      {tooBig && <p role="alert" className="text-red-700">This file is over {MAX_MB} MB.</p>}
      {needsTranscript && (
        <Field label="The exact words you say in it">
          <textarea dir="auto" rows={3} className="input" value={transcript} onChange={(e) => setTranscript(e.target.value.slice(0, 1000))} />
        </Field>
      )}
      <label className="flex items-center gap-2"><input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} />This is my own voice</label>
      <Button busy={busy} disabled={!file || tooBig || !own || (needsTranscript && !transcript.trim())} onClick={() => void upload()}>Upload</Button>
      {msg && <Alert tone={msg.ok ? "green" : "red"}>{msg.text}</Alert>}
    </div>
  );
}
