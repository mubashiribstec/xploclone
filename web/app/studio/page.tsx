"use client";

// Studio: long scripts, paragraph by paragraph. The list of scripts; one
// script opens at ?p=<id> (components/studio/Editor.tsx).

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import Editor from "@/components/studio/Editor";
import { Icon } from "@/components/Icon";
import { Alert, Badge, Button, Dialog, Empty, Field, Page, Skeleton } from "@/components/ui";
import VoiceSelect from "@/components/generate/VoiceSelect";
import { duration, isUrdu, postJson, readError, voiceState, voiceTitle, when } from "@/lib/client";
import { useVoices } from "@/lib/use-voices";

type Row = { id: string; title: string; voice_id: string; updated_at: number; blocks: number; ready: number; duration_s: number };

function Studio() {
  const router = useRouter();
  const open = useSearchParams().get("p");
  const { voices, state: voicesState } = useVoices();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");

  const load = useCallback(async () => {
    const r = await fetch("/api/projects", { cache: "no-store" }).catch(() => null);
    if (!r?.ok) return setError(r ? await readError(r) : "The voice server is not answering.");
    setError("");
    setRows((await r.json()).projects);
  }, []);
  useEffect(() => {
    if (!open) void load();
  }, [open, load]);
  useEffect(() => {
    if (!voiceId && voices.length) setVoiceId((voices.find((v) => voiceState(v).ready) ?? voices[0]).voice_id);
  }, [voices, voiceId]);

  async function create() {
    setBusy(true);
    setFormError("");
    const r = await postJson("/api/projects", { title, voice_id: voiceId, text }).catch(() => null);
    setBusy(false);
    if (!r?.ok) return setFormError(r ? await readError(r) : "Could not reach the server.");
    const p = await r.json();
    setAdding(false);
    setTitle("");
    setText("");
    router.push(`/studio?p=${p.id}`);
  }

  if (open) return <Editor key={open} id={open} voices={voices} />;
  const paragraphs = text.split(/\n\s*\n/).filter((t) => t.trim()).length;
  return (
    <Page
      title="Studio"
      intro="For long scripts. Each paragraph gets its own audio, so you can redo one sentence without redoing everything, then download the whole thing."
      actions={<Button variant="primary" icon="plus" onClick={() => setAdding(true)}>New script</Button>}
    >
      {error && <Alert actions={<Button size="sm" onClick={() => void load()}>Try again</Button>}>{error}</Alert>}
      {!rows && !error && <Skeleton rows={2} />}
      {rows?.length === 0 && (
        <Empty icon="studio" title="No scripts yet">
          <p>Paste a talk, a lesson or an audiobook chapter. Paragraphs become separate parts.</p>
          <Button variant="primary" className="mt-5" onClick={() => setAdding(true)}>Start a script</Button>
        </Empty>
      )}
      {rows && rows.length > 0 && (
        <ul className="card divide-y divide-zinc-200">
          {rows.map((r) => {
            const v = voices.find((x) => x.voice_id === r.voice_id);
            return (
              <li key={r.id}>
                <button type="button" onClick={() => router.push(`/studio?p=${r.id}`)} className="flex w-full items-center gap-4 px-4 py-3.5 text-left hover:bg-zinc-50 sm:px-5">
                  <span className="min-w-0 flex-1">
                    <span dir="auto" className="block truncate font-medium text-zinc-900">{r.title}</span>
                    <span className="block truncate text-xs text-zinc-500">{v ? voiceTitle(v) : r.voice_id} · {when(r.updated_at)}</span>
                  </span>
                  <Badge tone={r.blocks > 0 && r.ready === r.blocks ? "green" : "grey"}>{r.ready} of {r.blocks} ready</Badge>
                  <span className="hidden w-20 text-right text-xs tabular-nums text-zinc-500 sm:block">{duration(r.duration_s)}</span>
                  <Icon name="chevron" size={16} className="text-zinc-400" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <Dialog open={adding} onClose={() => setAdding(false)} title="New script">
        <div className="space-y-4">
          <Field label="Name"><input className="input" value={title} maxLength={120} placeholder="Lesson 1" onChange={(e) => setTitle(e.target.value)} /></Field>
          <VoiceSelect voices={voices} value={voiceId} loading={voicesState === "loading"} onChange={setVoiceId} />
          <Field label="Text" hint={paragraphs > 1 ? `${paragraphs} paragraphs, split at the empty lines.` : "Leave an empty line between paragraphs. You can also start empty."}>
            <textarea className="input min-h-40" dir="auto" lang={isUrdu(voices.find((v) => v.voice_id === voiceId)) ? "ur" : "en"} value={text} onChange={(e) => setText(e.target.value)} />
          </Field>
          {formError && <p role="alert" className="text-sm text-red-700">{formError}</p>}
          <Button variant="primary" className="w-full" busy={busy} disabled={!voiceId} onClick={() => void create()}>Create</Button>
        </div>
      </Dialog>
    </Page>
  );
}

export default function StudioPage() {
  return (
    <Suspense fallback={<Page title="Studio">{null}</Page>}>
      <Studio />
    </Suspense>
  );
}
