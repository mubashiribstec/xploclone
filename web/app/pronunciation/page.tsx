"use client";

// How names and words should be said (api/lexicon.py): your own list, used in
// every generation you make.

import { useEffect, useState } from "react";
import { useRef } from "react";
import { Alert, Button, Card, IconButton, Page, Skeleton, useToast } from "@/components/ui";
import { postJson, readError, voiceState } from "@/lib/client";
import { useGeneration } from "@/lib/use-generation";
import { useVoices } from "@/lib/use-voices";

type Entry = { word: string; say: string };
type Lists = { en: Entry[]; ur: Entry[] };
const EXAMPLES: Record<keyof Lists, Entry> = { en: { word: "Kingsbury", say: "Kingz-bree" }, ur: { word: "NHS", say: "این ایچ ایس" } };

export default function PronunciationPage() {
  const [lists, setLists] = useState<Lists | null>(null);
  const [saved, setSaved] = useState("");
  const [lang, setLang] = useState<keyof Lists>("en");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, showToast] = useToast();
  const { voices } = useVoices();
  const gen = useGeneration();
  const [trying, setTrying] = useState(-1);
  const sound = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    fetch("/api/pronunciation", { cache: "no-store" })
      .then(async (r) => {
        if (!r.ok) return setError(await readError(r));
        const d = await r.json();
        setLists(d);
        setSaved(JSON.stringify(d));
      })
      .catch(() => setError("The voice server is not answering."));
  }, []);

  const rows = lists?.[lang] ?? [];
  const set = (next: Entry[]) => setLists((l) => l && { ...l, [lang]: next });
  const dirty = lists !== null && JSON.stringify(lists) !== saved;

  async function save() {
    setBusy(true);
    setError("");
    const r = await postJson("/api/pronunciation", lists, "PUT").catch(() => null);
    setBusy(false);
    if (!r?.ok) return setError(r ? await readError(r) : "Could not reach the server.");
    const d = await r.json();
    setLists(d);
    setSaved(JSON.stringify(d));
    showToast("Saved. It applies from your next generation.");
  }

  const voice = voices.find((v) => voiceState(v).ready && (v.variant === "ur") === (lang === "ur"));
  async function hear(i: number) {
    if (!voice) return;
    setTrying(i);
    setError("");
    // The spelling itself, before it is saved.
    const o = await gen.run({ text: rows[i].say, voiceId: voice.voice_id });
    setTrying(-1);
    if (!o.ok) return o.cancelled ? undefined : setError(o.message);
    sound.current?.pause();
    sound.current = new Audio(URL.createObjectURL(o.result.blob));
    await sound.current.play().catch(() => {});
  }

  return (
    <Page narrow title="Pronunciation" intro="Teach the engine names, brands and abbreviations. Write how the word sounds, spelled the way you would read it aloud." actions={<Button variant="primary" busy={busy} disabled={!dirty} onClick={() => void save()}>Save</Button>}>
      <div className="mb-4 inline-flex rounded-[10px] bg-zinc-200 p-1" role="group" aria-label="Language">
        {(["en", "ur"] as const).map((l) => (
          <button key={l} type="button" aria-pressed={lang === l} onClick={() => setLang(l)} className={`min-h-8 rounded-lg px-4 text-sm font-medium ${lang === l ? "bg-white text-zinc-900 shadow-sm" : "text-zinc-600"}`}>
            {l === "en" ? "English" : "Urdu"}
          </button>
        ))}
      </div>
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}
      {!lists ? (
        !error && <Skeleton rows={1} />
      ) : (
        <Card label="Words">
          {rows.length > 0 && (
            <div className="mb-1 hidden gap-2 px-1 text-xs font-medium text-zinc-500 sm:grid sm:grid-cols-[1fr_1fr_5.5rem]">
              <span>When the text says</span>
              <span>say</span>
            </div>
          )}
          <ul className="space-y-2">
            {rows.map((e, i) => (
              <li key={i} className="grid grid-cols-[1fr_auto] gap-2 sm:grid-cols-[1fr_1fr_5.5rem]">
                <input aria-label={`Word ${i + 1}`} className="input" dir="auto" lang={lang} maxLength={60} value={e.word} placeholder={EXAMPLES[lang].word} onChange={(ev) => set(rows.map((r, j) => (j === i ? { ...r, word: ev.target.value } : r)))} />
                <input aria-label={`How to say word ${i + 1}`} className="input col-start-1 sm:col-start-auto" dir="auto" lang={lang} maxLength={120} value={e.say} placeholder={EXAMPLES[lang].say} onChange={(ev) => set(rows.map((r, j) => (j === i ? { ...r, say: ev.target.value } : r)))} />
                <span className="row-start-1 flex items-center sm:row-start-auto">
                  <IconButton icon="play" label={`Hear how word ${i + 1} is said`} disabled={!voice || gen.busy || !e.say.trim()} className={trying === i ? "animate-pulse !text-indigo-600" : ""} onClick={() => void hear(i)} />
                  <IconButton icon="trash" label={`Remove word ${i + 1}`} onClick={() => set(rows.filter((_, j) => j !== i))} />
                </span>
              </li>
            ))}
          </ul>
          {rows.length === 0 && <p className="text-sm text-zinc-600">No words yet. For example, write “{EXAMPLES[lang].word}” and say it as “{EXAMPLES[lang].say}”.</p>}
          <Button size="sm" icon="plus" className="mt-4" disabled={rows.length >= 200} onClick={() => set([...rows, { word: "", say: "" }])}>Add a word</Button>
        </Card>
      )}
      <p className="mt-4 text-xs leading-relaxed text-zinc-500">
        Whole words only, capital letters do not matter. Numbers, money, dates and common abbreviations are already spelled out for you; use “How it will be read” on the Generate page to check a text. Your list is yours alone.
      </p>
      {toast}
    </Page>
  );
}
