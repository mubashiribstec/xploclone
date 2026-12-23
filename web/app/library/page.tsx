"use client";

// Library: everything you generated, kept on the server. Search, listen,
// judge, download, use the text again.

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import Player from "@/components/Player";
import { engineName } from "@/components/engines";
import { Downloads, Rating } from "@/components/generate/ResultCard";
import { Icon } from "@/components/Icon";
import { Alert, Button, Empty, IconButton, LinkButton, Page, Skeleton, useConfirm } from "@/components/ui";
import { readError, store, voiceTitle, when } from "@/lib/client";
import { presetLabel } from "@/lib/style";
import { useVoices } from "@/lib/use-voices";

type Item = { id: string; voice_id: string; text: string; preset: string; speed?: number; take: number; engine: string; created_at: number; duration_s: number; rating: number };
type List = { items: Item[]; total: number; bytes_used: number; max_bytes: number; enabled: boolean };
type Summary = { by_voice_and_preset: Record<string, Record<string, { liked: number; disliked: number; total: number }>> };
const mb = (n: number) => `${Math.round(n / 1048576)} MB`;

export default function LibraryPage() {
  const router = useRouter();
  const { voices } = useVoices();
  const [query, setQuery] = useState("");
  const [voice, setVoice] = useState("");
  const [rating, setRating] = useState("");
  const [data, setData] = useState<List | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [confirm, ask] = useConfirm();
  const latest = useRef(0);

  const load = useCallback(async (offset: number) => {
    const mine = ++latest.current; // a slow answer to an old search is dropped
    setLoading(true);
    const q = new URLSearchParams({ limit: "20", offset: String(offset) });
    if (query.trim()) q.set("q", query.trim());
    if (voice) q.set("voice_id", voice);
    if (rating) q.set("rating", rating);
    const r = await fetch(`/api/library?${q}`, { cache: "no-store" }).catch(() => null);
    if (mine !== latest.current) return;
    setLoading(false);
    if (!r?.ok) return setError(r ? await readError(r) : "The voice server is not answering.");
    setError("");
    const d = (await r.json()) as List;
    setData(d);
    setItems((prev) => (offset ? [...prev, ...d.items] : d.items));
  }, [query, voice, rating]);
  useEffect(() => {
    const id = window.setTimeout(() => void load(0), query ? 250 : 0);
    return () => window.clearTimeout(id);
  }, [load, query]);
  const loadSummary = useCallback(() => void fetch("/api/library/summary").then(async (r) => r.ok && setSummary(await r.json())).catch(() => {}), []);
  useEffect(loadSummary, [loadSummary]);

  const name = (id: string) => {
    const v = voices.find((x) => x.voice_id === id);
    return v ? voiceTitle(v) : id;
  };
  const best = Object.entries(summary?.by_voice_and_preset ?? {}).flatMap(([v, presets]) => {
    const top = Object.entries(presets).filter(([, s]) => s.liked > s.disliked).sort((a, b) => b[1].liked - b[1].disliked - (a[1].liked - a[1].disliked))[0];
    return top ? [`${name(v)}: ${presetLabel(top[0])}`] : [];
  });
  const filtered = Boolean(query.trim() || voice || rating);
  const used = data && data.max_bytes ? data.bytes_used / data.max_bytes : 0;

  function reuse(i: Item) {
    store.set("xploclone-draft-v1", i.text);
    router.push(`/?voice=${encodeURIComponent(i.voice_id)}`);
  }

  return (
    <Page title="Library" intro="Everything you generated, kept on your server.">
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <label className="relative min-w-0 flex-1 basis-60">
          <span className="sr-only">Search the text</span>
          <Icon name="search" size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-zinc-400" />
          <input type="search" className="input !pl-9" placeholder="Search the text" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <select aria-label="Voice" className="input !w-auto max-w-full" value={voice} onChange={(e) => setVoice(e.target.value)}>
          <option value="">All voices</option>
          {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{voiceTitle(v)}</option>)}
        </select>
        <select aria-label="Rating" className="input !w-auto" value={rating} onChange={(e) => setRating(e.target.value)}>
          <option value="">Any rating</option>
          <option value="1">Sounds like me</option>
          <option value="-1">Not like me</option>
          <option value="0">Not rated</option>
        </select>
      </div>
      {error && <Alert actions={<Button size="sm" onClick={() => void load(0)}>Try again</Button>}>{error}</Alert>}
      {data && !data.enabled && <Alert tone="amber">The Library is turned off on this server, so nothing new is kept.</Alert>}
      {best.length > 0 && !filtered && <p className="mb-4 text-sm text-zinc-600">You liked these styles most. {best.join(" · ")}</p>}
      {!data && loading && <Skeleton rows={3} />}
      {data && items.length === 0 && !loading && (
        filtered ? (
          <Empty icon="search" title="Nothing matches"><Button className="mt-4" onClick={() => { setQuery(""); setVoice(""); setRating(""); }}>Clear the filters</Button></Empty>
        ) : (
          <Empty icon="library" title="Your Library is empty"><p>Whatever you generate is kept here, ready to play or download.</p><LinkButton href="/" variant="primary" className="mt-5">Generate something</LinkButton></Empty>
        )
      )}
      <ul className="space-y-3">
        {items.map((i) => (
          <li key={i.id} className="card p-4 sm:px-5">
            <p dir="auto" className="line-clamp-2 text-[15px] leading-relaxed text-zinc-900" title={i.text}>{i.text}</p>
            <p className="mb-3 mt-1 text-xs text-zinc-500">
              {[name(i.voice_id), engineName(i.engine), i.preset !== "default" && presetLabel(i.preset), i.speed && i.speed !== 1 && `${i.speed}×`, i.take > 1 && `take ${i.take}`, when(i.created_at)].filter(Boolean).join(" · ")}
            </p>
            <Player src={`/api/library/${i.id}/audio`} seconds={i.duration_s} label={i.text.slice(0, 40)} />
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Downloads libraryId={i.id} name={`xploclone-${i.voice_id}-${i.id.slice(-6)}`} />
              <Button size="sm" icon="edit" onClick={() => reuse(i)}>Use this text</Button>
              <span className="ml-auto flex items-center gap-1.5">
                <Rating id={i.id} value={i.rating} onChange={(v) => { setItems((p) => p.map((x) => (x.id === i.id ? { ...x, rating: v } : x))); loadSummary(); }} />
                <IconButton
                  icon="trash"
                  label="Delete"
                  onClick={() => ask({
                    title: "Delete this audio?",
                    body: "It is removed from your server. Studio scripts keep their own copy.",
                    action: "Delete",
                    run: async () => {
                      const r = await fetch(`/api/library/${i.id}`, { method: "DELETE" });
                      if (!r.ok) return readError(r);
                      setItems((p) => p.filter((x) => x.id !== i.id));
                      setData((d) => d && { ...d, total: d.total - 1 });
                    },
                  })}
                />
              </span>
            </div>
          </li>
        ))}
      </ul>
      {data && items.length > 0 && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-500">
          <span>
            {items.length} of {data.total} shown · {mb(data.bytes_used)} of {mb(data.max_bytes)} used
            {used > 0.8 ? ". When full, the oldest go first; the ones you liked go last." : ""}
          </span>
          {items.length < data.total && <Button size="sm" busy={loading} onClick={() => void load(items.length)}>Show more</Button>}
        </div>
      )}
      {confirm}
    </Page>
  );
}
