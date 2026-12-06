"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui";

// Library: every NEW generation is kept on the server (api/library.py) with
// what produced it. Rate takes (sounds like me / does not) to see which
// preset works best for each voice; download or delete anything.

type Item = {
  id: string;
  voice_id: string;
  text: string;
  preset: string;
  take: number;
  engine: string;
  created_at: number;
  duration_s: number;
  rating: number;
  latency_ms: number;
};
type ListResponse = { items: Item[]; total: number; bytes_used: number; max_bytes: number; enabled: boolean };
type Summary = { by_voice_and_preset: Record<string, Record<string, { liked: number; disliked: number; total: number }>> };

// Labels for the logged-in person's voices (the library only holds those).
type VoiceInfo = { voice_id: string; person?: string; label?: string };
const PAGE = 20;

function mb(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export default function LibraryPage() {
  const [voice, setVoice] = useState("");
  const [VOICE_LABEL, setVoiceLabels] = useState<Record<string, string>>({});

  useEffect(() => {
    fetch("/api/voices")
      .then((r) => (r.ok ? r.json() : { voices: [] }))
      .then((d: { voices?: VoiceInfo[] }) => {
        const map: Record<string, string> = {};
        for (const v of d.voices ?? []) map[v.voice_id] = v.person ? `${v.person} — ${v.label}` : (v.label ?? v.voice_id);
        setVoiceLabels(map);
      })
      .catch(() => setVoiceLabels({}));
  }, []);
  const [data, setData] = useState<ListResponse | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [busyId, setBusyId] = useState("");

  const load = useCallback(
    async (offset = 0) => {
      setState("loading");
      try {
        const q = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
        if (voice) q.set("voice_id", voice);
        const [listRes, sumRes] = await Promise.all([
          fetch(`/api/library?${q.toString()}`),
          fetch("/api/library/summary"),
        ]);
        if (!listRes.ok) throw new Error(String(listRes.status));
        const list = (await listRes.json()) as ListResponse;
        setData(list);
        setItems((prev) => (offset === 0 ? list.items : [...prev, ...list.items]));
        if (sumRes.ok) setSummary((await sumRes.json()) as Summary);
        setState("ok");
      } catch {
        setState("error");
      }
    },
    [voice],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  async function rate(item: Item, value: number) {
    const rating = item.rating === value ? 0 : value; // click again to clear
    setBusyId(item.id);
    const res = await fetch(`/api/library/${item.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rating }),
    });
    if (res.ok) {
      setItems((prev) => prev.map((i) => (i.id === item.id ? { ...i, rating } : i)));
      const s = await fetch("/api/library/summary");
      if (s.ok) setSummary((await s.json()) as Summary);
    }
    setBusyId("");
  }

  async function remove(item: Item) {
    if (!window.confirm("Delete this audio from the server?")) return;
    setBusyId(item.id);
    const res = await fetch(`/api/library/${item.id}`, { method: "DELETE" });
    if (res.ok) {
      setItems((prev) => prev.filter((i) => i.id !== item.id));
      setData((d) => (d ? { ...d, total: d.total - 1 } : d));
    }
    setBusyId("");
  }

  const best = Object.entries(summary?.by_voice_and_preset ?? {}).flatMap(([v, presets]) => {
    const ranked = Object.entries(presets)
      .filter(([, s]) => s.liked + s.disliked > 0)
      .sort((a, b) => b[1].liked - b[1].disliked - (a[1].liked - a[1].disliked));
    return ranked.length ? [{ voice: v, preset: ranked[0][0], stats: ranked[0][1] }] : [];
  });

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Library</h1>
          <p className="mt-1 text-sm text-zinc-600">
            Every new generation is kept on your server. Rate each take — &ldquo;sounds like
            me&rdquo; or not — to find the preset that works best for each voice.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-sm text-zinc-600" htmlFor="voice-filter">
            Voice
          </label>
          <select
            id="voice-filter"
            value={voice}
            onChange={(e) => setVoice(e.target.value)}
            className="rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All voices</option>
            {Object.entries(VOICE_LABEL).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {data && (
        <p className="mt-3 text-xs text-zinc-500">
          {data.enabled
            ? `${data.total} item${data.total === 1 ? "" : "s"} · ${mb(data.bytes_used)} of ${mb(data.max_bytes)} used — when full, the oldest go first (liked ones last).`
            : "The library is turned off on the server (XPLOCLONE_LIBRARY_MAX_MB=0)."}
        </p>
      )}

      {best.length > 0 && (
        <section className="mt-5 rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
          <h2 className="font-semibold">What you liked most so far</h2>
          <ul className="mt-1 list-disc pl-5">
            {best.map((b) => (
              <li key={b.voice}>
                {VOICE_LABEL[b.voice] ?? b.voice}: preset <strong>{b.preset}</strong> ({b.stats.liked}{" "}
                liked, {b.stats.disliked} not, of {b.stats.total})
              </li>
            ))}
          </ul>
        </section>
      )}

      {state === "error" && (
        <div role="alert" className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          Could not load the library. Check the Health page, then{" "}
          <button type="button" className="underline" onClick={() => void load(0)}>
            retry
          </button>
          .
        </div>
      )}

      <div className="mt-6 space-y-3">
        {items.map((item) => (
          <article key={item.id} className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-500">
              <span>
                <span className="font-medium text-zinc-800">{VOICE_LABEL[item.voice_id] ?? item.voice_id}</span> ·
                preset {item.preset} · take {item.take} · {item.duration_s} s ·{" "}
                {new Date(item.created_at * 1000).toLocaleString()}
              </span>
              <Badge tone={item.rating > 0 ? "green" : item.rating < 0 ? "red" : "grey"}>
                {item.rating > 0 ? "Sounds like me" : item.rating < 0 ? "Not like me" : "Not rated"}
              </Badge>
            </div>
            <p dir="auto" className="mt-2 line-clamp-3 text-sm text-zinc-800">
              {item.text}
            </p>
            <audio controls preload="none" src={`/api/library/${item.id}/audio`} className="mt-3 w-full" />
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              <button
                type="button"
                disabled={busyId === item.id}
                onClick={() => void rate(item, 1)}
                aria-pressed={item.rating === 1}
                className={`rounded-lg border px-3 py-1.5 font-medium ${item.rating === 1 ? "border-emerald-600 bg-emerald-600 text-white" : "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50"}`}
              >
                👍 Sounds like me
              </button>
              <button
                type="button"
                disabled={busyId === item.id}
                onClick={() => void rate(item, -1)}
                aria-pressed={item.rating === -1}
                className={`rounded-lg border px-3 py-1.5 font-medium ${item.rating === -1 ? "border-red-600 bg-red-600 text-white" : "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50"}`}
              >
                👎 Not like me
              </button>
              <a
                href={`/api/library/${item.id}/audio`}
                download={`xploclone-${item.voice_id}-${item.id}.wav`}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 font-medium text-zinc-700 hover:bg-zinc-50"
              >
                Download WAV
              </a>
              <button
                type="button"
                disabled={busyId === item.id}
                onClick={() => void remove(item)}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 font-medium text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </article>
        ))}
        {state === "ok" && items.length === 0 && (
          <p className="rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600">
            Nothing here yet — generate something on the Generate page.
          </p>
        )}
      </div>
      {data && items.length < data.total && (
        <button
          type="button"
          onClick={() => void load(items.length)}
          disabled={state === "loading"}
          className="mt-4 rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-50"
        >
          {state === "loading" ? "Loading…" : "Load more"}
        </button>
      )}
    </main>
  );
}
