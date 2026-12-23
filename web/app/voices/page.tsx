"use client";

// Voices: yours, and — for the owner — everyone else's on this server (listing
// is not using: only the person a voice belongs to can speak with it).

import { useRouter } from "next/navigation";
import { useState } from "react";
import EngineMatrix from "@/components/EngineMatrix";
import VoiceCard from "@/components/voices/VoiceCard";
import { Alert, Badge, Button, Card, Dialog, Disclosure, Empty, Field, Page, Skeleton, useConfirm } from "@/components/ui";
import { type Voice, postJson, readError, voiceState, voiceTitle } from "@/lib/client";
import { useVoices } from "@/lib/use-voices";

function AddVoice({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const [person, setPerson] = useState("");
  const [variant, setVariant] = useState("en-us");
  const [own, setOwn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const r = await postJson("/api/voices", { person: person.trim(), variant }).catch(() => null);
    setBusy(false);
    if (!r?.ok) return setError(r ? await readError(r) : "Could not reach the server.");
    router.push(`/record?voice=${encodeURIComponent((await r.json()).voice_id)}`);
  }
  return (
    <Dialog open={open} onClose={onClose} title="Add my voice">
      <form onSubmit={(e) => void add(e)} className="space-y-4">
        <Field label="Your name"><input className="input" value={person} maxLength={60} autoComplete="name" onChange={(e) => setPerson(e.target.value)} /></Field>
        <Field label="Language">
          <select className="input" value={variant} onChange={(e) => setVariant(e.target.value)}>
            <option value="en-us">English (US)</option>
            <option value="en-gb">English (British)</option>
            <option value="ur">Urdu (experimental)</option>
          </select>
        </Field>
        <label className="flex items-start gap-2 text-sm text-zinc-700"><input type="checkbox" className="mt-0.5" checked={own} onChange={(e) => setOwn(e.target.checked)} />This will be my own voice, not someone else&apos;s</label>
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <Button type="submit" variant="primary" className="w-full" busy={busy} disabled={!own || person.trim().length < 2}>Continue to recording</Button>
      </form>
    </Dialog>
  );
}

export default function VoicesPage() {
  const { voices, state, reload } = useVoices(true); // admin: everyone's; a member still gets only their own
  const [adding, setAdding] = useState(false);
  const [confirm, ask] = useConfirm();
  const mine = voices.filter((v) => v.mine !== false);
  const theirs = voices.filter((v) => v.mine === false);

  const remove = (v: Voice) =>
    ask({
      title: `Delete ${voiceTitle(v)}?`,
      body: `Everything goes with it: the recordings, all audio made with it and its Studio scripts${v.mine === false ? `. This is ${v.owner}'s voice; they cannot undo this` : ""}.`,
      action: "Delete voice",
      run: async () => {
        const r = await fetch(`/api/voices/${encodeURIComponent(v.voice_id)}`, { method: "DELETE" });
        if (!r.ok) return readError(r);
        await reload();
      },
    });

  return (
    <Page title="Voices" intro="A voice can only be used by the person it belongs to." actions={<Button variant="primary" icon="plus" onClick={() => setAdding(true)}>Add my voice</Button>}>
      {state === "error" && <Alert actions={<Button size="sm" onClick={() => void reload()}>Try again</Button>}>The voice server is not answering. See the Status page.</Alert>}
      {state === "loading" && voices.length === 0 && <Skeleton rows={3} />}
      {state === "ok" && mine.length === 0 && (
        <Empty icon="voices" title="You have no voice yet">
          <p>Add yours, read a short consent statement and a few sentences aloud, and it is ready.</p>
          <Button variant="primary" className="mt-5" onClick={() => setAdding(true)}>Add my voice</Button>
        </Empty>
      )}
      <div className="space-y-4">
        {mine.map((v) => <VoiceCard key={v.voice_id} voice={v} onChange={() => void reload()} onDelete={() => remove(v)} />)}
      </div>
      {theirs.length > 0 && (
        <section aria-labelledby="others" className="mt-9">
          <h2 id="others" className="text-base font-semibold text-zinc-900">Other people&apos;s voices</h2>
          <p className="mb-3 mt-0.5 text-sm text-zinc-600">You see them because you run this server. Only their owners can generate with them.</p>
          <ul className="card divide-y divide-zinc-200">
            {theirs.map((v) => {
              const st = voiceState(v);
              return (
                <li key={v.voice_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-5">
                  <span className="min-w-0 flex-1 basis-48">
                    <span className="block truncate font-medium text-zinc-900">{v.person}</span>
                    <span className="block text-xs text-zinc-500">{v.label} · signed in as {v.owner}</span>
                  </span>
                  <Badge tone={st.tone}>{st.text}</Badge>
                  <Button size="sm" variant="ghost" onClick={() => remove(v)}>Delete</Button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      <Card className="mt-9" label="Engines and voices">
        <Disclosure title="Which engine can speak which voice"><EngineMatrix /></Disclosure>
      </Card>
      <AddVoice open={adding} onClose={() => setAdding(false)} />
      {confirm}
    </Page>
  );
}
