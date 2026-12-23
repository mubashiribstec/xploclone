"use client";

// One generation at a time, start to finish (Generate and Studio share this):
// progress polling, Cancel, picking a job up again after a reload, and
// "play while it generates". A broken stream or a cancelled job is never
// returned as a result.

import { useCallback, useEffect, useRef, useState } from "react";
import type { JobStatus } from "@/components/JobProgress";
import { newJobId, postJson, readError, store, wavFromPcm16 } from "@/lib/client";

const ACTIVE_KEY = "xploclone-active-job-v1";

export type Knobs = { exaggeration: number; cfg_weight: number; temperature: number; top_p: number; repetition_penalty: number };
export type GenRequest = {
  text: string;
  voiceId: string;
  /** "" = the language's default engine. */
  engine?: string;
  /** Only for engines that take presets (components/engines.ts takesPresets). */
  style?: { preset: string } & Partial<Knobs>;
  speed?: number;
  take?: number;
  stream?: boolean;
};
export type GenResult = {
  blob: Blob;
  text: string;
  voiceId: string;
  engine: string;
  preset: string;
  watermark: string;
  latencyMs: number | null;
  take: number;
  cached: boolean;
  libraryId: string;
};
export type Outcome =
  | { ok: true; result: GenResult }
  | { ok: false; cancelled: boolean; message: string };

function toResult(blob: Blob, h: Headers, req: { text: string; voiceId: string; take?: number }): GenResult {
  const ms = Number(h.get("X-XploClone-Latency-Ms"));
  return {
    blob,
    text: req.text,
    voiceId: req.voiceId,
    engine: h.get("X-XploClone-Engine") ?? "",
    preset: h.get("X-XploClone-Preset") ?? "default",
    watermark: h.get("X-Watermark") ?? "none",
    latencyMs: Number.isFinite(ms) && ms > 0 ? ms : null,
    take: Number(h.get("X-Take")) || req.take || 1,
    cached: h.get("X-Cache") === "hit",
    libraryId: h.get("X-Library-Id") ?? "",
  };
}

const jobOf = (id: string): Promise<JobStatus | null> =>
  fetch(`/api/jobs/${id}`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);

/** The connection broke: ask the server what became of the job. */
async function whyBroken(id: string): Promise<Outcome> {
  const j = await jobOf(id);
  if (j?.stage === "cancelled") return { ok: false, cancelled: true, message: j.message || "Cancelled." };
  if (j?.stage === "error") return { ok: false, cancelled: false, message: j.error?.message ?? "The generation failed." };
  if (j) return { ok: false, cancelled: false, message: "The connection to the server was lost. If the generation finishes, it will be in your Library." };
  return { ok: false, cancelled: false, message: "Could not reach the server. Check your connection and the Status page." };
}

export function useGeneration(onResumed?: (o: Outcome, saved: { text: string; voiceId: string }) => void) {
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<JobStatus | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [polling, setPolling] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const busyRef = useRef(false);
  const ctxRef = useRef<AudioContext | null>(null);
  const resumed = useRef(false);
  const resumedCb = useRef(onResumed);
  resumedCb.current = onResumed;

  const stream = useCallback(async (jid: string, body: unknown, req: GenRequest): Promise<Outcome> => {
    // Created inside the click, as browsers require for sound.
    void ctxRef.current?.close().catch(() => {});
    const ctx = new AudioContext({ sampleRate: 24000 });
    ctxRef.current = ctx;
    const started = performance.now();
    const res = await postJson("/api/tts/stream", body).catch(() => null);
    if (!res) {
      void ctx.close();
      return whyBroken(jid);
    }
    if (!res.ok || !res.body) {
      void ctx.close();
      const code = await res.clone().json().then((d) => d?.detail?.code, () => "");
      return { ok: false, cancelled: code === "cancelled", message: await readError(res) };
    }
    const parts: Uint8Array[] = [];
    let odd: number | null = null; // a sample split across two network reads
    let next = 0;
    const reader = res.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        const bytes: Uint8Array = new Uint8Array(value.length + (odd === null ? 0 : 1));
        if (odd !== null) bytes[0] = odd;
        bytes.set(value, odd === null ? 0 : 1);
        odd = bytes.length % 2 ? bytes[bytes.length - 1] : null;
        const even = bytes.subarray(0, bytes.length - (bytes.length % 2));
        if (!even.length) continue;
        parts.push(even);
        const view = new DataView(even.buffer, even.byteOffset, even.byteLength);
        const buf = ctx.createBuffer(1, even.length / 2, 24000);
        const ch = buf.getChannelData(0);
        for (let i = 0; i < ch.length; i++) ch[i] = view.getInt16(i * 2, true) / 32768;
        const node = ctx.createBufferSource();
        node.buffer = buf;
        node.connect(ctx.destination);
        next = Math.max(next, ctx.currentTime + 0.05);
        node.start(next);
        next += buf.duration;
      }
    } catch {
      void ctx.close();
      const o = await whyBroken(jid);
      return !o.ok && !o.cancelled ? { ...o, message: `${o.message} The part you heard was not kept.` } : o;
    }
    const pcm = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let o = 0;
    for (const p of parts) {
      pcm.set(p, o);
      o += p.length;
    }
    const headers = new Headers(res.headers);
    headers.set("X-XploClone-Latency-Ms", String(Math.round(performance.now() - started)));
    if (headers.get("X-Cache") !== "hit") {
      const j = await jobOf(jid); // the job knows the Library id once it is done
      if (j?.library_id) headers.set("X-Library-Id", j.library_id);
    }
    return { ok: true, result: toResult(wavFromPcm16(pcm), headers, req) };
  }, []);

  const run = useCallback(
    async (req: GenRequest): Promise<Outcome> => {
      if (busyRef.current) return { ok: false, cancelled: false, message: "Another generation is running." };
      busyRef.current = true;
      setBusy(true);
      setJob(null);
      setCancelling(false);
      const jid = newJobId();
      setJobId(jid);
      setPolling(true);
      store.set(ACTIVE_KEY, { jobId: jid, text: req.text, voiceId: req.voiceId });
      const body = {
        voice_id: req.voiceId,
        text: req.text,
        ...(req.style ?? {}),
        ...(req.engine ? { engine: req.engine } : {}),
        ...(req.speed && req.speed !== 1 ? { speed: req.speed } : {}),
        take: req.take ?? 1,
        job_id: jid,
      };
      try {
        if (req.stream) return await stream(jid, body, req);
        const res = await postJson("/api/tts", body);
        if (!res.ok) {
          const code = await res.clone().json().then((d) => d?.detail?.code, () => "");
          return { ok: false, cancelled: code === "cancelled", message: await readError(res) };
        }
        return { ok: true, result: toResult(await res.blob(), res.headers, req) };
      } catch {
        return whyBroken(jid);
      } finally {
        busyRef.current = false;
        setBusy(false);
        store.remove(ACTIVE_KEY);
        window.setTimeout(() => !busyRef.current && setPolling(false), 2500); // one last poll: the final state
      }
    },
    [stream],
  );

  const cancel = useCallback(async () => {
    if (!jobId) return;
    setCancelling(true);
    const r = await fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" }).catch(() => null);
    if (!r?.ok) setCancelling(false);
  }, [jobId]);

  // Poll every 2 s while it runs. This also keeps it alive: a job nobody
  // polls for a minute is stopped (closed tab).
  useEffect(() => {
    if (!jobId || !polling) return;
    let stopped = false;
    const finish = (o: Outcome) => {
      resumed.current = false;
      busyRef.current = false;
      setBusy(false);
      setPolling(false);
      const saved = store.get(ACTIVE_KEY, { text: "", voiceId: "" });
      store.remove(ACTIVE_KEY);
      resumedCb.current?.(o, saved);
    };
    async function tick() {
      const r = await fetch(`/api/jobs/${jobId}`, { cache: "no-store" }).catch(() => null);
      if (stopped || !r) return; // network blip: the next tick tries again
      if (r.status === 404 && resumed.current)
        return finish({ ok: false, cancelled: false, message: "That generation is no longer known to the server (it may have restarted)." });
      if (!r.ok) return;
      const d = (await r.json()) as JobStatus;
      if (stopped) return;
      setJob(d);
      // A resumed page has no HTTP answer to wait for: finish here.
      if (!resumed.current || !["done", "error", "cancelled"].includes(d.stage)) return;
      if (d.stage !== "done")
        return finish({ ok: false, cancelled: d.stage === "cancelled", message: d.message || d.error?.message || "It did not finish." });
      const a = await fetch(`/api/jobs/${d.job_id}/audio`);
      const saved = store.get(ACTIVE_KEY, { text: "", voiceId: d.voice_id });
      if (a.ok) finish({ ok: true, result: toResult(await a.blob(), a.headers, { text: saved.text, voiceId: d.voice_id }) });
      else finish({ ok: false, cancelled: false, message: "It finished, but the audio is gone. Look in the Library." });
    }
    // The first look waits a moment: the request that starts the job left the
    // browser just now, and asking sooner answers 404.
    const first = window.setTimeout(() => void tick(), resumed.current ? 0 : 700);
    const id = window.setInterval(() => void tick(), 2000);
    return () => {
      stopped = true;
      window.clearTimeout(first);
      window.clearInterval(id);
    };
  }, [jobId, polling]);

  // A reload while a job runs: pick it up again instead of starting over.
  const canResume = onResumed !== undefined;
  useEffect(() => {
    if (!canResume) return;
    void fetch("/api/jobs", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : { jobs: [] }))
      .then((d: { jobs: JobStatus[] }) => {
        const running = d.jobs?.[0];
        if (!running || busyRef.current) return;
        resumed.current = true;
        busyRef.current = true;
        setBusy(true);
        setJob(running);
        setJobId(running.job_id);
        setPolling(true);
      })
      .catch(() => {});
  }, [canResume]);

  return { busy, job, jobId, cancelling, run, cancel, stopSound: () => void ctxRef.current?.close().catch(() => {}) };
}
