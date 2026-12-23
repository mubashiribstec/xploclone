"use client";

// One audio player for the whole app: play / pause, a waveform you can seek
// on, time, speed. Only one plays at a time. The audio is fetched on the first
// play, so a Library page with 50 items does not download 50 files.

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/Icon";
import { Spinner } from "@/components/ui";
import { clock } from "@/lib/client";

const BARS = 72;
let playing: HTMLAudioElement | null = null;

async function waveform(blob: Blob): Promise<number[]> {
  const ctx = new OfflineAudioContext(1, 1, 24000);
  const data = (await ctx.decodeAudioData(await blob.arrayBuffer())).getChannelData(0);
  const step = Math.max(1, Math.floor(data.length / BARS));
  const peaks = Array.from({ length: BARS }, (_, i) => {
    let max = 0;
    for (let j = i * step; j < Math.min(data.length, (i + 1) * step); j += 8) max = Math.max(max, Math.abs(data[j]));
    return max;
  });
  const top = Math.max(...peaks, 0.01);
  return peaks.map((p) => p / top);
}

export default function Player({ src, seconds, label = "audio", autoLoad = false }: { src: string; seconds?: number; label?: string; autoLoad?: boolean }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [state, setState] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [on, setOn] = useState(false);
  const [at, setAt] = useState(0);
  const [total, setTotal] = useState(seconds ?? 0);
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const url = useRef<string | null>(null);

  async function load(): Promise<boolean> {
    if (state === "ready") return true;
    setState("loading");
    try {
      const res = await fetch(src);
      if (!res.ok) throw new Error(String(res.status));
      const blob = await res.blob();
      url.current = URL.createObjectURL(blob);
      if (audio.current) audio.current.src = url.current;
      setState("ready");
      waveform(blob).then(setPeaks, () => {});
      return true;
    } catch {
      setState("error");
      return false;
    }
  }

  // A new source: start over.
  useEffect(() => {
    setState("idle");
    setOn(false);
    setAt(0);
    setPeaks(null);
    setTotal(seconds ?? 0);
    const el = audio.current;
    return () => {
      el?.pause();
      if (url.current) URL.revokeObjectURL(url.current);
      url.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src]);
  useEffect(() => {
    if (autoLoad && state === "idle") void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLoad, state]);

  async function toggle() {
    const el = audio.current;
    if (!el) return;
    if (on) return el.pause();
    if (!(await load())) return;
    if (playing && playing !== el) playing.pause();
    playing = el;
    await el.play().catch(() => setState("error"));
  }

  const done = total ? at / total : 0;
  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={() => void toggle()}
        aria-label={`${on ? "Pause" : "Play"} ${label}`}
        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-white transition-colors hover:bg-indigo-700"
      >
        {state === "loading" ? <Spinner /> : <Icon name={on ? "pause" : "play"} size={18} className={on ? "" : "ml-0.5"} />}
      </button>
      <div className="relative h-10 min-w-0 flex-1">
        <div aria-hidden="true" className="flex h-full items-center gap-[2px]">
          {(peaks ?? Array.from({ length: BARS }, () => 0.12)).map((p, i) => (
            <span
              key={i}
              className={`min-w-0 flex-1 rounded-full ${i / BARS < done ? "bg-indigo-500" : "bg-zinc-300"}`}
              style={{ height: `${Math.max(8, p * 100)}%` }}
            />
          ))}
        </div>
        <input
          type="range"
          min={0}
          max={total || 1}
          step={0.1}
          value={at}
          disabled={state !== "ready"}
          aria-label={`Position in ${label}`}
          aria-valuetext={`${clock(at)} of ${clock(total)}`}
          onChange={(e) => {
            const t = Number(e.target.value);
            if (audio.current) audio.current.currentTime = t;
            setAt(t);
          }}
          className="absolute inset-0 !h-full w-full !cursor-pointer !opacity-0"
        />
      </div>
      <span className="w-[5.5rem] shrink-0 text-right text-xs tabular-nums text-zinc-500">
        {state === "error" ? <span className="text-red-700">not available</span> : `${clock(at)} / ${clock(total)}`}
      </span>
      <audio
        ref={audio}
        preload="none"
        onPlay={() => setOn(true)}
        onPause={() => setOn(false)}
        onEnded={() => setAt(0)}
        onTimeUpdate={(e) => setAt(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => Number.isFinite(e.currentTarget.duration) && setTotal(e.currentTarget.duration)}
      />
    </div>
  );
}
