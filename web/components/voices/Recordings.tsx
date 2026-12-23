"use client";

// The recordings of one voice: which one is in use, listen, switch, delete.
// A cleaner one is only OFFERED — the voice never changes by itself (ND-P1).

import { useCallback, useEffect, useState } from "react";
import Player from "@/components/Player";
import { Alert, Badge, Button, type Tone, useConfirm } from "@/components/ui";
import { postJson, readError, when } from "@/lib/client";

type Clip = { id: string; original_name: string; uploaded_at: number; duration_s: number; transcript: string; score: { quality: number; clipped_pct: number; longest_pause_s: number; snr_db: number } };
type ClipList = {
  clips: Clip[];
  selection: { mode: "auto" | "pinned"; active: { clip: string } | null; suggested?: { clip: string; quality: number; active_quality: number } | null };
};
const quality = (q: number): [Tone, string] => (q >= 60 ? ["green", "Good"] : q >= 35 ? ["amber", "Fair"] : ["red", "Poor"]);

export default function Recordings({ voiceId, refreshKey, onChange }: { voiceId: string; refreshKey: number; onChange: () => void }) {
  const [data, setData] = useState<ClipList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, ask] = useConfirm();
  const base = `/api/voices/${voiceId}`;

  const load = useCallback(async () => {
    const r = await fetch(`${base}/clips`, { cache: "no-store" }).catch(() => null);
    if (r?.ok) setData(await r.json());
    else setError(r ? await readError(r) : "The voice server is not answering.");
  }, [base]);
  useEffect(() => void load(), [load, refreshKey]);

  async function choose(body: { mode: string; clip_id?: string }) {
    setBusy(true);
    setError("");
    const r = await postJson(`${base}/selection`, body).catch(() => null);
    setBusy(false);
    if (!r?.ok) return setError(r ? await readError(r) : "Could not reach the server.");
    setData(await r.json());
    onChange();
  }

  if (error) return <Alert>{error}</Alert>;
  if (!data) return <p className="text-sm text-zinc-500">Loading…</p>;
  if (!data.clips.length) return <p className="text-sm text-zinc-600">No recordings yet. Record it, or upload a file below.</p>;
  const active = data.selection.active?.clip;
  const offer = data.selection.suggested;
  const clips = [...data.clips].sort((a, b) => Number(b.id === active) - Number(a.id === active) || b.uploaded_at - a.uploaded_at);
  return (
    <div className="space-y-3">
      {offer && (
        <Alert tone="indigo" actions={<Button size="sm" variant="primary" busy={busy} onClick={() => void choose({ mode: "accept" })}>Use the cleaner one</Button>}>
          A cleaner recording is available ({Math.round(offer.quality)} against {Math.round(offer.active_quality)}). Cleaner is not always more like you: listen to both first.
        </Alert>
      )}
      <ul className="divide-y divide-zinc-200">
        {clips.map((c) => {
          const [tone, word] = quality(c.score.quality);
          const problems = [c.score.clipped_pct > 0.1 && "too loud in places", c.score.longest_pause_s > 1.5 && "has a long pause", c.score.snr_db < 15 && "background noise"].filter(Boolean);
          return (
            <li key={c.id} className="py-3 first:pt-0">
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className="min-w-0 max-w-full truncate text-sm font-medium text-zinc-900">{c.original_name || "Recording"}</span>
                {c.id === active && <Badge tone="indigo">In use</Badge>}
                {offer?.clip === c.id && <Badge tone="grey">Cleaner</Badge>}
                <Badge tone={tone}>{word}</Badge>
                <span className="text-xs text-zinc-500">{when(c.uploaded_at)}{problems.length ? ` · ${problems.join(", ")}` : ""}</span>
              </div>
              <Player src={`${base}/clips/${c.id}/audio`} seconds={c.duration_s} label={c.original_name || "recording"} />
              {c.transcript && <p dir="auto" className="mt-1.5 line-clamp-2 text-xs text-zinc-500">“{c.transcript}”</p>}
              <div className="mt-2 flex gap-2">
                {c.id !== active && <Button size="sm" disabled={busy} onClick={() => void choose({ mode: "pinned", clip_id: c.id })}>Use this one</Button>}
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => ask({
                    title: "Delete this recording?",
                    body: c.id === active && data.clips.length > 1 ? "It is the one in use. The best remaining recording takes over." : c.id === active ? "It is the only one: the voice cannot speak until you add another." : "It is removed from your server.",
                    action: "Delete",
                    run: async () => {
                      const r = await fetch(`${base}/clips/${c.id}`, { method: "DELETE" });
                      if (!r.ok) return readError(r);
                      setData(await r.json());
                      onChange();
                    },
                  })}
                >
                  Delete
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
      {data.selection.mode === "pinned" && (
        <p className="text-xs text-zinc-500">
          You chose this recording. <button type="button" className="underline" onClick={() => void choose({ mode: "auto" })}>Let XploClone suggest a cleaner one</button>
        </p>
      )}
      {confirm}
    </div>
  );
}
