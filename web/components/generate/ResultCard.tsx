"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import Player from "@/components/Player";
import { engineName } from "@/components/engines";
import { Badge, Button, buttonClass } from "@/components/ui";
import { Icon } from "@/components/Icon";
import { duration, postJson } from "@/lib/client";
import { presetLabel } from "@/lib/style";
import type { GenResult } from "@/lib/use-generation";

/** 👍 / 👎 for one Library item: "sounds like me" or not. */
export function Rating({ id, value, onChange }: { id: string; value: number; onChange: (v: number) => void }) {
  async function rate(v: number) {
    const next = value === v ? 0 : v; // pressing it again clears it
    const res = await postJson(`/api/library/${id}`, { rating: next }, "PATCH").catch(() => null);
    if (res?.ok) onChange(next);
  }
  return (
    <span className="inline-flex gap-1.5">
      {([[1, "up", "Sounds like me", "border-emerald-300 bg-emerald-50 text-emerald-800"], [-1, "down", "Not like me", "border-red-300 bg-red-50 text-red-800"]] as const).map(([v, icon, label, on]) => (
        <button
          key={v}
          type="button"
          aria-pressed={value === v}
          aria-label={label}
          title={label}
          onClick={() => void rate(v)}
          className={`inline-flex h-8 min-w-9 items-center justify-center rounded-[10px] border px-2 transition-colors ${value === v ? on : "border-zinc-300 bg-white text-zinc-600 hover:bg-zinc-50"}`}
        >
          <Icon name={icon} size={16} />
        </button>
      ))}
    </span>
  );
}

export function Downloads({ libraryId, name, blobUrl }: { libraryId: string; name: string; blobUrl?: string }) {
  const wav = libraryId ? `/api/library/${libraryId}/audio` : blobUrl;
  return (
    <>
      <a href={wav} download={`${name}.wav`} className={buttonClass("secondary", "sm")}><Icon name="download" size={15} />WAV</a>
      {libraryId && (
        <a href={`/api/library/${libraryId}/audio?format=mp3`} download={`${name}.mp3`} className={buttonClass("secondary", "sm")}><Icon name="download" size={15} />MP3</a>
      )}
    </>
  );
}

export const WATERMARK: Record<string, string> = {
  "perth-preserved": "Watermarked",
  "perth-unverified": "Watermarked (not verified)",
  none: "No watermark",
};

export default function ResultCard({ result, title = "Result", onAgain, busy }: { result: GenResult; title?: string; onAgain?: () => void; busy?: boolean }) {
  const url = useMemo(() => URL.createObjectURL(result.blob), [result.blob]);
  useEffect(() => () => URL.revokeObjectURL(url), [url]);
  const [rating, setRating] = useState(0);
  useEffect(() => setRating(0), [result.libraryId]);
  const meta = [
    engineName(result.engine),
    result.preset !== "default" && presetLabel(result.preset),
    result.take > 1 && `take ${result.take}`,
    result.cached ? "same as before, from the cache" : result.latencyMs !== null && `made in ${duration(result.latencyMs / 1000)}`,
  ].filter(Boolean);
  return (
    <section aria-label={title} className="card rise p-4 sm:p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        <Badge tone={result.watermark === "none" ? "amber" : "grey"}>{WATERMARK[result.watermark] ?? result.watermark}</Badge>
      </div>
      <Player src={url} label="the result" autoLoad />
      <p className="mt-2 text-xs text-zinc-500">{meta.join(" · ")}</p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Downloads libraryId={result.libraryId} blobUrl={url} name={`xploclone-${result.voiceId}-${result.libraryId.slice(-6) || "audio"}`} />
        {onAgain && (
          <Button size="sm" icon="refresh" disabled={busy || result.take >= 10} onClick={onAgain} title="Say the same text again: each take sounds a little different.">
            Another take
          </Button>
        )}
        {result.libraryId && (
          <span className="ml-auto flex items-center gap-2 text-xs text-zinc-500">
            Sounds like you?
            <Rating id={result.libraryId} value={rating} onChange={setRating} />
          </span>
        )}
      </div>
      {result.libraryId && (
        <p className="mt-3 text-xs text-zinc-500">Saved in your <Link href="/library" className="underline">Library</Link>.</p>
      )}
    </section>
  );
}
