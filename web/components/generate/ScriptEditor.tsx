"use client";

// The text box: insert a pause or a laugh where the cursor is, load a sample,
// and see exactly what will be read before spending minutes on it.

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui";
import { postJson } from "@/lib/client";

export const MAX_CHARS = 5000;

const SAMPLES = {
  en: [
    { label: "Greeting", text: "Hello, thank you for speaking with me today. I hope you are doing well, and I am glad we could find a time to talk." },
    { label: "Phone call", text: "Hi, I am calling about the care assistant role in Kingsbury. The shift is Monday to Friday, 9am-5pm, and the pay is £14.50 per hour. [pause] Would you like me to book you in for an interview this week?" },
    { label: "Short talk", text: "Good morning. Today I want to talk about how we prepare for a job interview.\nFirst, read the job description carefully, and write down three examples from your own work.\nSecond, practise saying them out loud, slowly, in short sentences.\nAnd third, arrive early, dress smartly, and bring a printed copy of your CV." },
  ],
  ur: [
    { label: "Short", text: "السلام علیکم۔" },
    { label: "Greeting", text: "السلام علیکم۔ آپ سے بات کر کے بہت خوشی ہوئی۔ کیا آپ کل صبح 10 بجے فارغ ہیں؟" },
  ],
};

type Part = { text: string; pause_s: number };

export default function ScriptEditor({ text, onText, urdu, voiceId, disabled }: { text: string; onText: (t: string) => void; urdu: boolean; voiceId: string; disabled?: boolean }) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [preview, setPreview] = useState(false);
  const [parts, setParts] = useState<Part[] | null>(null);
  const over = text.length > MAX_CHARS;

  function insert(mark: string) {
    const el = box.current;
    const at = el?.selectionStart ?? text.length;
    const to = el?.selectionEnd ?? at;
    const before = text.slice(0, at);
    const piece = `${before && !/\s$/.test(before) ? " " : ""}${mark} `;
    onText(before + piece + text.slice(to).replace(/^ /, ""));
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(at + piece.length, at + piece.length);
    });
  }

  useEffect(() => {
    if (!preview || !voiceId || over) return;
    const id = window.setTimeout(async () => {
      const r = await postJson("/api/preview", { voice_id: voiceId, text }).catch(() => null);
      setParts(r?.ok ? (await r.json()).parts : null);
    }, 350);
    return () => window.clearTimeout(id);
  }, [preview, text, voiceId, over]);

  return (
    <div>
      <label htmlFor="text" className="sr-only">Text to speak</label>
      <textarea
        id="text"
        ref={box}
        value={text}
        lang={urdu ? "ur" : "en"}
        dir={text ? "auto" : urdu ? "rtl" : "ltr"}
        disabled={disabled}
        aria-invalid={over}
        aria-describedby="text-count"
        onChange={(e) => onText(e.target.value)}
        placeholder={urdu ? "یہاں لکھیں…" : "Type or paste what your voice should say…"}
        className="block min-h-56 w-full resize-y border-0 bg-transparent px-4 py-4 text-base leading-relaxed text-zinc-900 outline-none placeholder:text-zinc-400 focus:outline-none sm:px-5"
      />
      <div className="flex flex-wrap items-center gap-1.5 border-t border-zinc-200 px-3 py-2">
        <Button size="sm" variant="ghost" onClick={() => insert("[pause]")} title="A pause of 0.6 s. Write [pause 2s] for a longer one.">+ Pause</Button>
        {!urdu && (
          <>
            <Button size="sm" variant="ghost" onClick={() => insert("[laugh]")}>+ Laugh</Button>
            <Button size="sm" variant="ghost" onClick={() => insert("[sigh]")}>+ Sigh</Button>
          </>
        )}
        <select
          aria-label="Load a sample text"
          value=""
          onChange={(e) => onText(SAMPLES[urdu ? "ur" : "en"][Number(e.target.value)].text)}
          className="min-h-8 rounded-lg bg-transparent px-2 text-xs font-medium text-zinc-600 hover:bg-zinc-100"
        >
          <option value="" disabled>Samples</option>
          {SAMPLES[urdu ? "ur" : "en"].map((s, i) => <option key={s.label} value={i}>{s.label}</option>)}
        </select>
        <Button size="sm" variant="ghost" aria-pressed={preview} onClick={() => setPreview((p) => !p)}>
          {preview ? "Hide how it is read" : "How it will be read"}
        </Button>
        <span className="ml-auto flex items-center gap-2">
          {text && <Button size="sm" variant="ghost" onClick={() => onText("")}>Clear</Button>}
          <span id="text-count" className={`text-xs tabular-nums ${over ? "font-medium text-red-700" : "text-zinc-500"}`}>
            {text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()}
          </span>
        </span>
      </div>
      {over && (
        <p role="alert" className="border-t border-zinc-200 px-4 py-3 text-sm text-red-700 sm:px-5">
          {(text.length - MAX_CHARS).toLocaleString()} characters too many for one generation. Use{" "}
          <Link href="/studio" className="font-medium underline">Studio</Link> for long scripts: it works paragraph by paragraph.
        </p>
      )}
      {preview && !over && (
        <div className="border-t border-zinc-200 bg-zinc-50 px-4 py-3 text-sm leading-relaxed text-zinc-700 sm:px-5" lang={urdu ? "ur" : "en"} dir="auto">
          {parts?.length ? (
            parts.map((p, i) => (
              <span key={i}>
                {p.text}{" "}
                {p.pause_s > 0 && <span className="mx-1 rounded bg-zinc-200 px-1.5 py-0.5 text-xs text-zinc-600" lang="en">pause {p.pause_s} s</span>}
              </span>
            ))
          ) : (
            <span className="text-zinc-500" lang="en">{text.trim() ? "Reading…" : "Nothing to read yet."}</span>
          )}
          <p className="mt-2 text-xs text-zinc-500" lang="en" dir="ltr">
            Something said wrong? Teach it on the <Link href="/pronunciation" className="underline">Pronunciation</Link> page.
          </p>
        </div>
      )}
    </div>
  );
}
